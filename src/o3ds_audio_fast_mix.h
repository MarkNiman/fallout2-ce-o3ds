// Old 3DS personal-use fork: modified audio mixing path.
#ifndef FALLOUT_O3DS_AUDIO_FAST_MIX_H
#define FALLOUT_O3DS_AUDIO_FAST_MIX_H

#include <algorithm>
#include <cstdint>
#include <cstring>

namespace fallout {
namespace o3ds_audio {

constexpr int kBlockFrames = 256;
constexpr int kOutputFrameBytes = 4; // signed native-endian 16-bit stereo

// Only bypass SDL_AudioStream when there is no resampling, the output is
// signed native-endian S16 stereo, and all positions are whole PCM frames.
inline bool canMix(int bits, int channels, unsigned int size,
    unsigned int position, int outputBytes)
{
    if ((bits != 8 && bits != 16) || (channels != 1 && channels != 2)
        || outputBytes <= 0 || outputBytes % kOutputFrameBytes != 0) {
        return false;
    }
    const unsigned int frameBytes = (bits / 8) * channels;
    return size >= frameBytes && size % frameBytes == 0
        && position <= size && position % frameBytes == 0;
}

inline std::int16_t readSample(const std::uint8_t* samples, int bits)
{
    if (bits == 8) {
        std::int8_t value;
        std::memcpy(&value, samples, sizeof(value));
        return static_cast<std::int16_t>(static_cast<int>(value) * 256);
    }
    std::int16_t value;
    std::memcpy(&value, samples, sizeof(value));
    return value;
}

// Preconditions: canMix, non-null source/destination. The caller owns the
// existing voice lock. Mix is the normal SDL mixer (volume and saturation
// stay unchanged). Cursor advances only for frames actually mixed.
template <typename Mix>
void mixSameRateS16Stereo(const std::uint8_t* source, unsigned int size,
    int bits, int channels, unsigned int& position, bool& playing,
    bool looping, std::uint8_t* destination, int outputBytes, Mix mix)
{
    const unsigned int sampleBytes = bits / 8;
    const unsigned int inputFrameBytes = sampleBytes * channels;
    std::int16_t converted[kBlockFrames * 2];
    while (playing && outputBytes >= kOutputFrameBytes) {
        if (position >= size) {
            if (!looping) {
                playing = false;
                break;
            }
            position = 0;
        }

        const unsigned int frameCount = std::min(
            (size - position) / inputFrameBytes,
            static_cast<unsigned int>(outputBytes / kOutputFrameBytes));
        const unsigned int frames = (bits == 16 && channels == 2)
            ? frameCount
            : std::min(frameCount, static_cast<unsigned int>(kBlockFrames));
        const auto* input = source + position;
        const int bytes = static_cast<int>(frames * kOutputFrameBytes);

        if (bits == 16 && channels == 2) {
            // No copy or format conversion for native stereo PCM.
            mix(destination, input, bytes);
        } else {
            for (unsigned int i = 0; i < frames; ++i) {
                const auto* frame = input + i * inputFrameBytes;
                converted[2 * i] = readSample(frame, bits);
                converted[2 * i + 1] = channels == 1
                    ? converted[2 * i]
                    : readSample(frame + sampleBytes, bits);
            }
            mix(destination, reinterpret_cast<const std::uint8_t*>(converted), bytes);
        }

        position += frames * inputFrameBytes;
        destination += bytes;
        outputBytes -= bytes;
        if (position == size) {
            if (looping) {
                position = 0;
            } else {
                playing = false;
            }
        }
    }
}

} // namespace o3ds_audio
} // namespace fallout

#endif
