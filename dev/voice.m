#include "win32hle.h"

#import <AVFoundation/AVFoundation.h>
#include <SDL2/SDL.h>
#include <opus/opus.h>
#include <pthread.h>
#include <stdint.h>
#include <string.h>

extern int cnc_guest_readable(uint32_t, uint64_t);
extern int cnc_guest_readwrite(uint32_t, uint64_t);
extern int cnc_vancouver_has_connected_peer(void);

enum {
    VOICE_RATE = 16000,
    VOICE_FRAME = VOICE_RATE / 50,
    VOICE_QUEUE = 4 * VOICE_FRAME,
    VOICE_PAYLOAD = 120,
    VOICE_PEERS = 16,
    VOICE_INVALID = 0x80070057u,
    VOICE_MEMORY = 0x8007000eu,
    VOICE_UNAVAILABLE = 0x80004001u
};

static const uint8_t voice_format[] = {'V', 'O', 'P', '1'};
static const uint8_t voice_hello[] = {'V', 'O', 'P', 'H'};
static const SDL_AudioSpec voice_spec = {
    .freq = VOICE_RATE,
    .format = AUDIO_S16SYS,
    .channels = 1,
    .samples = 256,
};

typedef struct {
    uint64_t user;
    OpusDecoder *decoder;
    uint64_t last_audio;
    int processing, muted, ready;
    int16_t pcm[VOICE_QUEUE];
    unsigned first, count;
} RemoteVoice;

static pthread_mutex_t voice_lock = PTHREAD_MUTEX_INITIALIZER;
static RemoteVoice remote_voices[VOICE_PEERS];
static uint32_t voice_vtable, voice_object;
static SDL_AudioDeviceID microphone, speakers;
static OpusEncoder *encoder;
static int audio_initialized, local_registered, local_processing, permission_requested;
static uint64_t last_local_audio, next_device_attempt, next_output_attempt, next_voice_hello;

static const char *selected_device(int recording) {
    const char *name = getenv(recording ? "PCNATIVE_VANCOUVER_VOICE_INPUT" : "PCNATIVE_VANCOUVER_VOICE_OUTPUT");
    return name && *name ? name : NULL;
}

static uint64_t voice_user(unsigned argument) {
    return (uint64_t)A32(argument) | (uint64_t)A32(argument + 1) << 32;
}

static RemoteVoice *find_talker(uint64_t user) {
    for (unsigned i = 0; i < VOICE_PEERS; ++i) {
        if (remote_voices[i].user == user) return &remote_voices[i];
    }
    return NULL;
}

static void close_microphone(void) {
    if (microphone) SDL_CloseAudioDevice(microphone);
    if (encoder) opus_encoder_destroy(encoder);
    microphone = 0;
    encoder = NULL;
    last_local_audio = 0;
    next_device_attempt = 0;
}

static int initialize_audio(void) {
    if (!audio_initialized) audio_initialized = SDL_InitSubSystem(SDL_INIT_AUDIO) == 0;
    return audio_initialized;
}

static void open_microphone(void) {
    if (microphone || SDL_GetTicks64() < next_device_attempt) return;
    next_device_attempt = SDL_GetTicks64() + 1000;
    @autoreleasepool {
        AVAuthorizationStatus status = [AVCaptureDevice authorizationStatusForMediaType:AVMediaTypeAudio];
        if (status == AVAuthorizationStatusNotDetermined && !permission_requested) {
            permission_requested = 1;
            dispatch_async(dispatch_get_main_queue(), ^{
                [AVCaptureDevice requestAccessForMediaType:AVMediaTypeAudio completionHandler:^(BOOL granted) {
                    (void)granted;
                }];
            });
        }
        if (status != AVAuthorizationStatusAuthorized || !initialize_audio()) return;
    }
    int error;
    encoder = opus_encoder_create(VOICE_RATE, 1, OPUS_APPLICATION_VOIP, &error);
    if (!encoder) return;
    opus_encoder_ctl(encoder, OPUS_SET_BITRATE(24000));
    opus_encoder_ctl(encoder, OPUS_SET_DTX(1));
    microphone = SDL_OpenAudioDevice(selected_device(1), 1, &voice_spec, NULL, 0);
    if (microphone) SDL_PauseAudioDevice(microphone, 0);
    else {
        opus_encoder_destroy(encoder);
        encoder = NULL;
    }
}

/* SDL calls this with the playback device locked. Only the sample queues
 * are shared with the callback. */
static void mix_voice(void *context, Uint8 *audio, int bytes) {
    (void)context;
    int16_t *samples = (int16_t *)audio;
    for (unsigned i = 0; i < (unsigned)bytes / sizeof *samples; ++i) {
        int32_t mixed = 0;
        for (unsigned j = 0; j < VOICE_PEERS; ++j) {
            RemoteVoice *voice = &remote_voices[j];
            if (voice->count) {
                mixed += voice->pcm[voice->first];
                voice->first = (voice->first + 1) % VOICE_QUEUE;
                --voice->count;
            }
        }
        if (mixed > INT16_MAX) mixed = INT16_MAX;
        if (mixed < INT16_MIN) mixed = INT16_MIN;
        samples[i] = (int16_t)mixed;
    }
}

static void queue_voice(RemoteVoice *voice, const int16_t *samples, unsigned count) {
    if (!speakers && SDL_GetTicks64() >= next_output_attempt) {
        next_output_attempt = SDL_GetTicks64() + 1000;
        if (!initialize_audio()) return;
        SDL_AudioSpec output = voice_spec;
        output.callback = mix_voice;
        speakers = SDL_OpenAudioDevice(selected_device(0), 0, &output, NULL, 0);
        if (speakers) SDL_PauseAudioDevice(speakers, 0);
    }
    if (!speakers) return;
    SDL_LockAudioDevice(speakers);
    if (voice->count + count > VOICE_QUEUE) {
        unsigned discard = voice->count + count - VOICE_QUEUE;
        voice->first = (voice->first + discard) % VOICE_QUEUE;
        voice->count -= discard;
    }
    for (unsigned i = 0; i < count; ++i) {
        voice->pcm[(voice->first + voice->count + i) % VOICE_QUEUE] = samples[i];
    }
    voice->count += count;
    SDL_UnlockAudioDevice(speakers);
}

static void reset_talker(RemoteVoice *voice) {
    if (speakers) SDL_LockAudioDevice(speakers);
    voice->first = voice->count = 0;
    if (speakers) SDL_UnlockAudioDevice(speakers);
    voice->last_audio = 0;
    if (voice->decoder) opus_decoder_ctl(voice->decoder, OPUS_RESET_STATE);
}

static void voice_release(void) {
    pthread_mutex_lock(&voice_lock);
    if (A32(0) == voice_object && MEM32(voice_object + 4) == 1) {
        close_microphone();
        if (speakers) SDL_CloseAudioDevice(speakers);
        speakers = 0;
        next_output_attempt = next_voice_hello = 0;
        for (unsigned i = 0; i < VOICE_PEERS; ++i) {
            if (remote_voices[i].decoder) opus_decoder_destroy(remote_voices[i].decoder);
        }
        memset(remote_voices, 0, sizeof remote_voices);
        if (audio_initialized) SDL_QuitSubSystem(SDL_INIT_AUDIO);
        audio_initialized = local_registered = local_processing = 0;
        voice_object = 0;
    }
    hle_com_Release();
    pthread_mutex_unlock(&voice_lock);
}

static void local_mode(int enabled) {
    if (A32(1) != 0) RET(VOICE_INVALID, 4);
    pthread_mutex_lock(&voice_lock);
    local_processing = enabled;
    if (!enabled) close_microphone();
    pthread_mutex_unlock(&voice_lock);
    RET(0, 4);
}

static void voice_start_local(void) { local_mode(1); }
static void voice_stop_local(void) { local_mode(0); }

static void voice_register_local(void) {
    if (A32(1) != 0) RET(VOICE_INVALID, 2);
    pthread_mutex_lock(&voice_lock);
    local_registered = 1;
    pthread_mutex_unlock(&voice_lock);
    RET(0, 2);
}

static void voice_unregister_local(void) {
    if (A32(1) != 0) RET(VOICE_INVALID, 2);
    pthread_mutex_lock(&voice_lock);
    local_registered = local_processing = 0;
    close_microphone();
    pthread_mutex_unlock(&voice_lock);
    RET(0, 2);
}

static void voice_register_remote(void) {
    const uint64_t user = voice_user(1);
    if (!user) RET(VOICE_INVALID, 6);
    pthread_mutex_lock(&voice_lock);
    RemoteVoice *voice = find_talker(user);
    if (!voice) {
        voice = find_talker(0);
        if (voice) {
            int error;
            voice->decoder = opus_decoder_create(VOICE_RATE, 1, &error);
            if (voice->decoder) {
                voice->user = user;
                voice->muted = 1;
            } else voice = NULL;
        }
    }
    pthread_mutex_unlock(&voice_lock);
    RET(voice ? 0 : VOICE_MEMORY, 6);
}

static void voice_unregister_remote(void) {
    pthread_mutex_lock(&voice_lock);
    RemoteVoice *voice = voice_user(1) ? find_talker(voice_user(1)) : NULL;
    if (voice) {
        reset_talker(voice);
        opus_decoder_destroy(voice->decoder);
        voice->decoder = NULL;
        voice->user = 0;
        voice->processing = voice->muted = voice->ready = 0;
    }
    pthread_mutex_unlock(&voice_lock);
    RET(voice ? 0 : VOICE_INVALID, 3);
}

static void remote_mode(int enabled) {
    pthread_mutex_lock(&voice_lock);
    RemoteVoice *voice = voice_user(1) ? find_talker(voice_user(1)) : NULL;
    if (voice) {
        voice->processing = enabled;
        if (!enabled) {
            voice->ready = 0;
            reset_talker(voice);
        }
    }
    pthread_mutex_unlock(&voice_lock);
    RET(voice ? 0 : VOICE_INVALID, 5);
}

static void voice_start_remote(void) { remote_mode(1); }
static void voice_stop_remote(void) { remote_mode(0); }

static void voice_remote_list(void) {
    const uint32_t size = A32(1), output = A32(2);
    if (!cnc_guest_readwrite(size, sizeof(uint32_t))) RET(VOICE_INVALID, 3);
    const uint32_t capacity = MEM32(size);
    uint64_t users[VOICE_PEERS];
    unsigned count = 0;
    pthread_mutex_lock(&voice_lock);
    for (unsigned i = 0; i < VOICE_PEERS; ++i) {
        if (remote_voices[i].user) users[count++] = remote_voices[i].user;
    }
    pthread_mutex_unlock(&voice_lock);
    MEM32(size) = count;
    if (count > capacity) RET(0x8007007au, 3);
    if (count) {
        if (!cnc_guest_readwrite(output, count * sizeof(*users))) RET(VOICE_INVALID, 3);
        memcpy(hle_ptr(output), users, count * sizeof(*users));
    }
    RET(0, 3);
}

static void voice_local_talking(void) {
    pthread_mutex_lock(&voice_lock);
    int talking = A32(1) == 0 && last_local_audio && SDL_GetTicks64() - last_local_audio < 200;
    pthread_mutex_unlock(&voice_lock);
    RET(talking, 2);
}

static void voice_headset_present(void) {
    pthread_mutex_lock(&voice_lock);
    int present = A32(1) == 0 && microphone != 0;
    pthread_mutex_unlock(&voice_lock);
    RET(present, 2);
}

static void voice_remote_talking(void) {
    pthread_mutex_lock(&voice_lock);
    const RemoteVoice *voice = find_talker(voice_user(1));
    const int talking = voice && voice->last_audio && SDL_GetTicks64() - voice->last_audio < 200;
    pthread_mutex_unlock(&voice_lock);
    RET(talking, 3);
}

static int has_active_remote_talker(int confirmed) {
    for (unsigned i = 0; i < VOICE_PEERS; ++i) {
        const RemoteVoice *voice = &remote_voices[i];
        if (voice->processing && (!confirmed || voice->ready)) return 1;
    }
    return 0;
}

static void voice_recording_ready(void) {
    pthread_mutex_lock(&voice_lock);
    const int connected = local_registered && local_processing &&
        cnc_vancouver_has_connected_peer() && has_active_remote_talker(0);
    /* A joining client can register a remote talker before receiving the
     * session's voice option. Open the mic only after a voice peer responds. */
    if (connected && has_active_remote_talker(1)) open_microphone();
    else if (microphone) close_microphone();
    unsigned queued = microphone ? SDL_GetQueuedAudioSize(microphone) : 0;
    if (queued > 4 * VOICE_QUEUE * sizeof(int16_t)) {
        SDL_ClearQueuedAudio(microphone);
        queued = 0;
    }
    const int ready = connected &&
        (queued >= VOICE_FRAME * sizeof(int16_t) || SDL_GetTicks64() >= next_voice_hello);
    pthread_mutex_unlock(&voice_lock);
    RET(ready, 1);
}

static void voice_local_data(void) {
    const uint32_t size = A32(3), packets = A32(4);
    if (A32(1) != 0 || !cnc_guest_readwrite(size, sizeof(uint32_t)) ||
        !cnc_guest_readwrite(packets, sizeof(uint32_t))) {
        RET(VOICE_INVALID, 5);
    }
    const uint32_t capacity = MEM32(size);
    MEM32(size) = MEM32(packets) = 0;
    if (capacity < sizeof voice_format + VOICE_PAYLOAD ||
        !cnc_guest_readwrite(A32(2), sizeof voice_format + VOICE_PAYLOAD)) {
        RET(VOICE_INVALID, 5);
    }

    uint8_t packet[sizeof voice_format + VOICE_PAYLOAD];
    int16_t samples[VOICE_FRAME];
    uint32_t bytes = 0;
    pthread_mutex_lock(&voice_lock);
    const uint64_t now = SDL_GetTicks64();
    if (microphone && SDL_DequeueAudio(microphone, samples, sizeof samples) == sizeof samples) {
        const int encoded = opus_encode(encoder, samples, VOICE_FRAME, packet + sizeof voice_format, VOICE_PAYLOAD);
        if (encoded > 2) {
            last_local_audio = now;
            memcpy(packet, voice_format, sizeof voice_format);
            bytes = sizeof voice_format + (uint32_t)encoded;
        }
    }
    if (!bytes && now >= next_voice_hello) {
        memcpy(packet, voice_hello, sizeof voice_hello);
        bytes = sizeof voice_hello;
        next_voice_hello = now + 250;
    }
    pthread_mutex_unlock(&voice_lock);
    if (bytes) {
        memcpy(hle_ptr(A32(2)), packet, bytes);
        MEM32(size) = bytes;
        MEM32(packets) = 1;
    }
    RET(0, 5);
}

static void voice_set_playback_priority(void) {
    pthread_mutex_lock(&voice_lock);
    RemoteVoice *voice = voice_user(1) ? find_talker(voice_user(1)) : NULL;
    if (voice && A32(3) == 0) {
        voice->muted = A32(4) == UINT32_MAX;
        if (voice->muted) reset_talker(voice);
    }
    pthread_mutex_unlock(&voice_lock);
    RET(0, 5);
}

static void voice_incoming_data(void) {
    const uint32_t size = A32(4);
    if (!cnc_guest_readwrite(size, sizeof(uint32_t))) RET(VOICE_INVALID, 5);
    const uint32_t bytes = MEM32(size);
    if (bytes < sizeof voice_format || bytes > sizeof voice_format + VOICE_PAYLOAD ||
        !cnc_guest_readable(A32(3), bytes)) RET(0, 5);
    const uint8_t *packet = hle_ptr(A32(3));
    const int hello = bytes == sizeof voice_hello && !memcmp(packet, voice_hello, sizeof voice_hello);
    const int audio = bytes > sizeof voice_format && !memcmp(packet, voice_format, sizeof voice_format);
    if (!hello && !audio) RET(0, 5);

    pthread_mutex_lock(&voice_lock);
    RemoteVoice *voice = voice_user(1) ? find_talker(voice_user(1)) : NULL;
    if (voice && voice->processing) voice->ready = 1;
    if (voice && voice->processing && audio && !voice->muted) {
        int16_t output[VOICE_FRAME];
        int decoded = opus_decode(voice->decoder, packet + sizeof voice_format,
                                  bytes - sizeof voice_format, output, VOICE_FRAME, 0);
        if (decoded > 0) {
            voice->last_audio = SDL_GetTicks64();
            queue_voice(voice, output, (unsigned)decoded);
        }
    }
    pthread_mutex_unlock(&voice_lock);
    RET(0, 5);
}

static void voice_unknown_two(void) { RET(VOICE_UNAVAILABLE, 2); }

static void voice_create(void) {
    if (!cnc_guest_readwrite(A32(2), sizeof(uint32_t))) RET(VOICE_INVALID, 3);
    MEM32(A32(2)) = 0;
    pthread_mutex_lock(&voice_lock);
    if (!voice_object) voice_object = hle_com_new(voice_vtable, 8);
    else ++MEM32(voice_object + 4);
    const uint32_t object = voice_object;
    pthread_mutex_unlock(&voice_lock);
    MEM32(A32(2)) = object;
    RET(object ? 0 : VOICE_MEMORY, 3);
}

int cnc_vancouver_voice_available(void) {
    pthread_mutex_lock(&voice_lock);
    const int available = voice_object != 0;
    pthread_mutex_unlock(&voice_lock);
    return available;
}

void cnc_vancouver_register_voice(void) {
    static const win32hle_shim methods[] = {
        {"IXHVEngine::AddRef", hle_com_AddRef},
        {"IXHVEngine::Release", voice_release},
        {"IXHVEngine::Slot08", voice_unknown_two},
        {"IXHVEngine::StartLocalProcessingModes", voice_start_local},
        {"IXHVEngine::StopLocalProcessingModes", voice_stop_local},
        {"IXHVEngine::StartRemoteProcessingModes", voice_start_remote},
        {"IXHVEngine::StopRemoteProcessingModes", voice_stop_remote},
        {"IXHVEngine::Slot1C", voice_unknown_two},
        {"IXHVEngine::RegisterLocalTalker", voice_register_local},
        {"IXHVEngine::UnregisterLocalTalker", voice_unregister_local},
        {"IXHVEngine::RegisterRemoteTalker", voice_register_remote},
        {"IXHVEngine::UnregisterRemoteTalker", voice_unregister_remote},
        {"IXHVEngine::GetRemoteTalkers", voice_remote_list},
        {"IXHVEngine::IsLocalTalking", voice_local_talking},
        {"IXHVEngine::IsHeadsetPresent", voice_headset_present},
        {"IXHVEngine::IsRemoteTalking", voice_remote_talking},
        {"IXHVEngine::GetDataReadyFlags", voice_recording_ready},
        {"IXHVEngine::GetLocalChatData", voice_local_data},
        {"IXHVEngine::SetPlaybackPriority", voice_set_playback_priority},
        {"IXHVEngine::SubmitIncomingChatData", voice_incoming_data},
        {NULL, NULL},
    };
    static const win32hle_shim imports[] = {
        {"xlive.dll#5008", voice_create},
        {NULL, NULL},
    };
    voice_vtable = hle_com_vtable(methods);
    win32hle_register(imports);
}
