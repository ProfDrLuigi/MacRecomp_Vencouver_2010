#import <AVFoundation/AVFoundation.h>
#include <SDL2/SDL.h>
#include <math.h>
#include <objc/runtime.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static SDL_AudioDeviceID test_mic;
static SDL_AudioCallback original_output;
static void *original_context;
static Uint64 next_frame;
static uint64_t cursor;
static unsigned tone_received;
static double local_frequency, remote_frequency;

static AVAuthorizationStatus synthetic_authorization(id object, SEL selector, AVMediaType type) {
    (void)object; (void)selector; (void)type;
    return AVAuthorizationStatusAuthorized;
}

__attribute__((constructor))
static void use_synthetic_audio(void) {
    const char *driver = getenv("SDL_AUDIODRIVER");
    if (!driver || strcmp(driver, "dummy")) abort();
    const char *role = getenv("VAN_TEST_LOCAL_LINK_ROLE");
    if (!role || (strcmp(role, "host") && strcmp(role, "client"))) abort();
    local_frequency = !strcmp(role, "client") ? 660.0 : 440.0;
    remote_frequency = !strcmp(role, "client") ? 440.0 : 660.0;
    Method method = class_getClassMethod([AVCaptureDevice class], @selector(authorizationStatusForMediaType:));
    method_setImplementation(method, (IMP)synthetic_authorization);
}

static double strength(const int16_t *samples, size_t count, double frequency) {
    double real = 0, imag = 0;
    for (size_t i = 0; i < count; ++i) {
        const double phase = 2 * M_PI * frequency * i / 16000.0;
        real += samples[i] * cos(phase);
        imag += samples[i] * sin(phase);
    }
    return 2 * hypot(real, imag) / count;
}

static void test_output(void *context, Uint8 *samples, int bytes) {
    (void)context;
    original_output(original_context, samples, bytes);
    const size_t count = (size_t)bytes / sizeof(int16_t);
    if (count < 160) return;
    const double remote = strength((const int16_t *)samples, count, remote_frequency);
    const double local = strength((const int16_t *)samples, count, local_frequency);
    if (remote > 900 && remote > 3 * local) {
        if (++tone_received % 100 == 0) {
            fprintf(stderr, "[voice-test] remote %.0f Hz frames=%u\n", remote_frequency, tone_received);
        }
        if (tone_received == 6) {
            fprintf(stderr, "[voice-test] received %.0f Hz remote tone in six playback buffers\n",
                    remote_frequency);
        }
    }
}

static SDL_AudioDeviceID open_test_audio(const char *device, int capture,
                                        const SDL_AudioSpec *desired, SDL_AudioSpec *obtained, int changes) {
    if (!desired || desired->freq != 16000 || desired->channels != 1 || desired->format != AUDIO_S16SYS)
        return SDL_OpenAudioDevice(device, capture, desired, obtained, changes);

    const char *driver = SDL_GetCurrentAudioDriver();
    if (!driver || strcmp(driver, "dummy")) abort();
    if (getenv("VAN_TEST_DEVICE_ROUTING")) {
        const char *expected = capture ? "Test Microphone" : "Test Speakers";
        if (!device || strcmp(device, expected)) abort();
        fprintf(stderr, "[voice-test] selected %s\n", device);
        device = NULL;
    }
    SDL_AudioSpec spec = *desired;
    if (!capture && spec.callback) {
        original_output = spec.callback;
        original_context = spec.userdata;
        spec.callback = test_output;
        tone_received = 0;
    }
    SDL_AudioDeviceID handle = SDL_OpenAudioDevice(device, capture, &spec, obtained, changes);
    if (capture) {
        test_mic = handle;
        next_frame = SDL_GetTicks64();
        cursor = 0;
        fprintf(stderr, "[voice-test] synthetic %.0f Hz input device %u\n", local_frequency, handle);
    }
    return handle;
}

static Uint32 test_queued(SDL_AudioDeviceID device) {
    if (test_mic && device == test_mic) return SDL_GetTicks64() >= next_frame ? 640 : 0;
    return SDL_GetQueuedAudioSize(device);
}

static Uint32 test_dequeue(SDL_AudioDeviceID device, void *target, Uint32 bytes) {
    if (!test_mic || device != test_mic) return SDL_DequeueAudio(device, target, bytes);
    if (SDL_GetTicks64() < next_frame) return 0;
    int16_t *samples = target;
    for (Uint32 i = 0; i < bytes / sizeof(*samples); ++i) {
        const double phase = 2 * M_PI * local_frequency * (cursor++) / 16000.0;
        samples[i] = (int16_t)(7000 * sin(phase));
    }
    next_frame += 20;
    return bytes;
}

static void close_test_audio(SDL_AudioDeviceID device) {
    if (test_mic && device == test_mic) {
        fprintf(stderr, "[voice-test] capture closed\n");
        test_mic = 0;
    }
    SDL_CloseAudioDevice(device);
}

__attribute__((used, section("__DATA,__interpose")))
static const void *const audio_interposers[][2] = {
    {(const void *)open_test_audio, (const void *)SDL_OpenAudioDevice},
    {(const void *)test_queued, (const void *)SDL_GetQueuedAudioSize},
    {(const void *)test_dequeue, (const void *)SDL_DequeueAudio},
    {(const void *)close_test_audio, (const void *)SDL_CloseAudioDevice},
};
