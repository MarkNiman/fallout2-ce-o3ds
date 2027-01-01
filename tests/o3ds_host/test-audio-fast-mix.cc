// Synthetic PCM only. Compare the optimized mixer with real SDL2.
#include "o3ds_audio_fast_mix.h"

#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <dlfcn.h>
#include <random>
#include <vector>

using fallout::o3ds_audio::canMix;
using fallout::o3ds_audio::mixSameRateS16Stereo;

struct SDL_AudioStream;
using Format = std::uint16_t;
#if __BYTE_ORDER__ == __ORDER_BIG_ENDIAN__
constexpr Format kS16 = 0x9010;
#else
constexpr Format kS16 = 0x8010;
#endif
constexpr Format kS8 = 0x8008;

template <typename T>
T loadSymbol(void* lib, const char* name)
{
    auto symbol = reinterpret_cast<T>(dlsym(lib, name));
    if (!symbol) {
        std::fprintf(stderr, "Missing SDL2 symbol: %s\n", name);
        std::abort();
    }
    return symbol;
}

int main()
{
    auto lib = dlopen("libSDL2-2.0.so.0", RTLD_NOW);
    if (!lib) {
        std::fprintf(stderr, "SDL2 runtime required: %s\n", dlerror());
        return 1;
    }
    auto makeStream = loadSymbol<SDL_AudioStream*(*)(Format,std::uint8_t,int,Format,std::uint8_t,int)>(lib, "SDL_NewAudioStream");
    auto put = loadSymbol<int(*)(SDL_AudioStream*, const void*, int)>(lib, "SDL_AudioStreamPut");
    auto get = loadSymbol<int(*)(SDL_AudioStream*, void*, int)>(lib, "SDL_AudioStreamGet");
    auto release = loadSymbol<void(*)(SDL_AudioStream*)>(lib, "SDL_FreeAudioStream");
    auto mix = loadSymbol<void(*)(std::uint8_t*, const std::uint8_t*, Format, std::uint32_t, int)>(lib, "SDL_MixAudioFormat");

    assert(!canMix(24, 2, 2048, 0, 1024));
    assert(!canMix(16, 3, 2048, 0, 1024));
    assert(!canMix(16, 2, 0, 0, 1024));
    assert(!canMix(16, 2, 3, 0, 1024));
    assert(!canMix(16, 2, 16, 1, 1024));
    assert(!canMix(16, 2, 16, 20, 1024));
    assert(!canMix(16, 2, 16, 0, 3));
    assert(canMix(16, 2, 16, 16, 1024));

    std::mt19937 random(0x3D5);
    unsigned long long legacyCalls = 0, fastCalls = 0;
    unsigned int cases = 0;
    for (int bits : {8,16}) for (int channels : {1,2})
    for (bool loop : {false,true})
    for (unsigned framesInSource : {1u,2u,17u,255u,256u,257u,1023u,1024u,2049u})
    for (int volume : {0,17,64,128}) {
        unsigned frameSize = (bits / 8) * channels;
        unsigned size = framesInSource * frameSize;
        std::vector<std::uint8_t> source(size);
        for (auto& sample : source) sample = static_cast<std::uint8_t>(random());
        for (unsigned startingFrame : {0u, framesInSource/2, framesInSource}) {
            auto* converter = makeStream(bits == 16 ? kS16 : kS8,
                channels, 22050, kS16, 2, 22050);
            assert(converter);
            unsigned referencePos = startingFrame * frameSize;
            unsigned fastPos = referencePos;
            bool referencePlaying = true, fastPlaying = true;
            for (int framesInCallback : {1,17,255,256,257,1024}) {
                const int len = framesInCallback * 4;
                std::vector<std::uint8_t> expected(len), actual(len);
                // Nonzero destination exercises volume and saturation against
                // an already mixed voice.
                for (auto& sample : expected) sample = static_cast<std::uint8_t>(random());
                actual = expected;
                unsigned destPos = 0;
                while (referencePlaying && destPos < expected.size()) {
                    if (referencePos >= size) {
                        if (!loop) { referencePlaying = false; break; }
                        referencePos = 0;
                    }
                    std::uint8_t pcm[4];
                    assert(put(converter, source.data() + referencePos, frameSize) == 0);
                    assert(get(converter, pcm, 4) == 4);
                    mix(expected.data() + destPos, pcm, kS16, 4, volume);
                    ++legacyCalls;
                    destPos += 4;
                    referencePos += frameSize;
                    if (referencePos == size) {
                        if (loop) referencePos = 0;
                        else referencePlaying = false;
                    }
                }
                mixSameRateS16Stereo(source.data(), size, bits, channels,
                    fastPos, fastPlaying, loop, actual.data(), len,
                    [&](std::uint8_t* dst, const std::uint8_t* src, int bytes) {
                        assert(bytes > 0 && bytes % 4 == 0);
                        mix(dst, src, kS16, bytes, volume);
                        ++fastCalls;
                    });
                assert(expected == actual);
                assert(referencePos == fastPos);
                assert(referencePlaying == fastPlaying);
                ++cases;
            }
            release(converter);
        }
    }
    std::printf("PASS: %u synthetic callback comparisons (exact PCM, cursor, status)\n", cases);
    std::printf("SDL mix calls in this corpus: %llu legacy -> %llu fast\n", legacyCalls, fastCalls);
    // Representative long stereo and mono voices, one 1024-frame callback.
    std::vector<std::uint8_t> source(4096), destination(4096);
    for (int channels : {1,2}) {
        unsigned position = 0;
        bool playing = true;
        int calls = 0;
        mixSameRateS16Stereo(source.data(), 4096, 16, channels, position,
            playing, false, destination.data(), 4096,
            [&](std::uint8_t* dst, const std::uint8_t* src, int bytes) {
                mix(dst,src,kS16,bytes,128);
                ++calls;
            });
        assert(calls == (channels == 2 ? 1 : 4));
        std::printf("Long %s S16 voice: 1024 legacy mix calls -> %d\n",
            channels == 1 ? "mono" : "stereo", calls);
    }
    dlclose(lib);
}
