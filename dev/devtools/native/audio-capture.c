#include <SDL3/SDL.h>
#include <stdio.h>
#include <stdlib.h>

static FILE *recording;
static SDL_AudioStream *recorded_stream;
static SDL_AudioStream *open_stream(SDL_AudioDeviceID device, const SDL_AudioSpec *spec,
                                   SDL_AudioStreamCallback callback, void *data) {
    SDL_AudioStream *stream = SDL_OpenAudioDeviceStream(device, spec, callback, data);
    if (!recording && stream && spec && spec->format == SDL_AUDIO_F32 &&
        SDL_IsAudioDevicePlayback(device)) {
        const char *path = getenv("VANCOUVER_CAPTURE_AUDIO");
        if (path) {
            recording = fopen(path, "wb");
            recorded_stream = stream;
            fprintf(stderr, "[audio-capture] %d Hz %d channels float32 (%p)\n", spec->freq, spec->channels, (void*)recording);
        }
    }
    return stream;
}
static bool put_stream(SDL_AudioStream *stream, const void *buf, int len) {
    if (stream == recorded_stream && recording && len > 0) fwrite(buf, 1, (size_t)len, recording);
    return SDL_PutAudioStreamData(stream, buf, len);
}
static void destroy_stream(SDL_AudioStream *stream) {
    SDL_DestroyAudioStream(stream);
    if (stream == recorded_stream && recording) {
        fclose(recording);
        recording = NULL;
        recorded_stream = NULL;
    }
}
#define HOOK(new, old) __attribute__((used, section("__DATA,__interpose"))) \
  static const struct { const void *replacement, *original; } hook_##old = { (const void*)new, (const void*)old }
HOOK(open_stream, SDL_OpenAudioDeviceStream);
HOOK(put_stream, SDL_PutAudioStreamData);
HOOK(destroy_stream, SDL_DestroyAudioStream);
