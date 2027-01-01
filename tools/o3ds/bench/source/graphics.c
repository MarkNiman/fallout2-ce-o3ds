// Repeatable, asset-free sprite workload. Keep the two eyes in one C3D frame.
#include <3ds.h>
#include <citro2d.h>
#include <stdlib.h>
#include <string.h>

#include "bench.h"
#include "graphics.h"

enum {
    WARMUP = 24, SAMPLES = 240,
    TILE_COLS = 15, TILE_ROWS = 31, BEACON_COLS = 8, BEACON_ROWS = 7,
    SPRITES = TILE_COLS * TILE_ROWS + BEACON_COLS * BEACON_ROWS,
};

typedef struct {
    double frame_ms[SAMPLES];
    double cpu_ms, gpu_ms, elapsed;
} SampleSet;

// PICA200 stores RGBA8 in 8x8 Morton-order tiles. The two sprites share one
// 64x32 atlas, avoiding runtime conversion, uploads and file I/O in the loop.
static unsigned texel(unsigned x, unsigned y)
{
    unsigned index = ((y / 8) * 8 + x / 8) * 64;
    for (unsigned i = 0; i < 3; ++i) {
        index |= ((x >> i) & 1) << (2 * i);
        index |= ((y >> i) & 1) << (2 * i + 1);
    }
    return index;
}

static void fill_atlas(C3D_Tex *atlas)
{
    u32 *pixels = atlas->data;
    for (int y = 0; y < 32; ++y) {
        for (int x = 0; x < 32; ++x) {
            int dx = abs(2 * x - 31);
            int d = dx + 2 * abs(2 * y - 15);
            pixels[texel(x, y)] = d > 32 ? 0 : (d > 28 ? 0x46646bff : 0x233842ff);

            int cap = dx + 2 * abs(2 * y - 17);
            u32 color = 0;
            if (dx + 2 * abs(2 * y - 51) < 28) color = 0x07102099;
            if (dx < 14 && y >= 9 && y <= 26 - dx / 4)
                color = x < 16 ? 0xc07742ff : 0x713f31ff;
            if (cap < 16) color = 0xffd282ff;
            else if (cap < 24 && y < 11) color = 0xffbb4933;
            pixels[texel(32 + x, y)] = color;
        }
    }
    C3D_TexFlush(atlas);
}

static bool draw_eye(C3D_RenderTarget *target, C3D_Tex *atlas, int frame, int eye)
{
    static const Tex3DS_SubTexture tile = {
        .width = 32, .height = 16, .left = 0, .top = 1, .right = 0.5f, .bottom = 0.5f
    };
    static const Tex3DS_SubTexture beacon = {
        .width = 32, .height = 32, .left = 0.5f, .top = 1, .right = 1, .bottom = 0
    };
    C2D_Image floor_tile = { .tex = atlas, .subtex = &tile };
    C2D_Image lamp = { .tex = atlas, .subtex = &beacon };
    int pan = abs((frame / 2) % 32 - 16) - 8;
    C2D_TargetClear(target, C2D_Color32(15, 26, 34, 255));
    C2D_SceneBegin(target);
    for (int y = 0; y < TILE_ROWS; ++y) {
        for (int x = 0; x < TILE_COLS; ++x) {
            int px = 32 * x - 32 + (y & 1) * 16 + pan - eye;
            if (!C2D_DrawImageAt(floor_tile, px, 8 * y - 8, 0.1f, NULL, 1, 1))
                return false;
        }
    }
    for (int y = 0; y < BEACON_ROWS; ++y) {
        for (int x = 0; x < BEACON_COLS; ++x) {
            int px = 48 * x + 8 + (y & 1) * 16 + pan + eye;
            if (!C2D_DrawImageAt(lamp, px, 32 * y + 8, 0.2f, NULL, 1, 1))
                return false;
        }
    }
    return true;
}

static int compare_ms(const void *a, const void *b)
{
    const double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

static bool sample_scene(C3D_RenderTarget *left, C3D_RenderTarget *right,
                         C3D_Tex *atlas, SampleSet *samples)
{
    const bool stereo = right != NULL;
    bench_status(stereo ? "Stereo sprites (2 eyes)" : "Mono sprites (1 eye)");
    gfxSet3D(stereo);
    double last = 0;
    // The next blocking FrameBegin fences the last draw. Its timestamp closes
    // the previous interval. Submit one unmeasured guard frame to pair Begin/End.
    for (int i = 0; i <= WARMUP + SAMPLES; ++i) {
        if (bench_cancelled()) return false;
        if (!C3D_FrameBegin(C3D_FRAME_SYNCDRAW)) {
            bench_error("gpu", "FrameBegin failed");
            return false;
        }
        double now = bench_now();
        if (i > WARMUP) {
            samples->frame_ms[i - WARMUP - 1] = 1000.0 * (now - last);
            samples->elapsed += now - last;
            samples->gpu_ms += C3D_GetDrawingTime();
        }
        last = now;
        bool ok = draw_eye(left, atlas, i, stereo ? 1 : 0);
        if (ok && stereo) ok = draw_eye(right, atlas, i, -1);
        C3D_FrameEnd(0);
        if (!ok) {
            bench_error("gpu", "Sprite submission failed");
            return false;
        }
        if (i >= WARMUP && i < WARMUP + SAMPLES)
            samples->cpu_ms += C3D_GetProcessingTime();
    }
    if (samples->elapsed <= 0 || samples->gpu_ms <= 0) {
        bench_error("gpu", "Invalid timer readings");
        return false;
    }
    qsort(samples->frame_ms, SAMPLES, sizeof(double), compare_ms);
    const int p95 = (95 * SAMPLES + 99) / 100 - 1;
    bench_metric(stereo ? "stereo_hz" : "mono_hz", SAMPLES / samples->elapsed, "Hz");
    bench_metric(stereo ? "stereo_p95" : "mono_p95", samples->frame_ms[p95], "ms");
    bench_metric(stereo ? "stereo_cpu" : "mono_cpu", samples->cpu_ms / SAMPLES, "ms");
    bench_metric(stereo ? "stereo_gpu" : "mono_gpu", samples->gpu_ms / SAMPLES, "ms");
    return true;
}

void bench_graphics(void)
{
    if (!C3D_Init(C3D_DEFAULT_CMDBUF_SIZE)) {
        bench_error("gpu", "C3D_Init failed");
        return;
    }
    if (!C2D_Init(2 * SPRITES + 8)) {
        bench_error("gpu", "C2D_Init failed");
        C3D_Fini();
        return;
    }
    C2D_Prepare();
    C3D_RenderTarget *left = C2D_CreateScreenTarget(GFX_TOP, GFX_LEFT);
    C3D_RenderTarget *right = C2D_CreateScreenTarget(GFX_TOP, GFX_RIGHT);
    C3D_Tex atlas;
    bool have_atlas = C3D_TexInit(&atlas, 64, 32, GPU_RGBA8);
    if (!left || !right || !have_atlas) {
        bench_error("gpu", "Cannot allocate targets or atlas");
    } else {
        fill_atlas(&atlas);
        SampleSet mono = {0}, stereo = {0};
        bench_metric("gpu_frames_per_mode", SAMPLES, "frames");
        bench_metric("gpu_sprites", SPRITES, "sprites/eye");
        if (sample_scene(left, NULL, &atlas, &mono)) {
            bench_poll_power();
            bench_metric("stereo_slider", osGet3DSliderState(), "ratio");
            if (sample_scene(left, right, &atlas, &stereo))
                bench_metric("stereo_gpu_ratio", stereo.gpu_ms / mono.gpu_ms, "ratio");
        }
    }
    // Deleting linked targets drains the queue before freeing the atlas/VBO.
    if (right) C3D_RenderTargetDelete(right);
    if (left) C3D_RenderTargetDelete(left);
    if (have_atlas) C3D_TexDelete(&atlas);
    C2D_Fini();
    C3D_Fini();
    gfxSet3D(false);
    // Present a mono framebuffer so the last stereo pair does not persist
    // on the top screen during subsequent runs (e.g. the battery log).
    u16 width, height;
    u8 *frame = gfxGetFramebuffer(GFX_TOP, GFX_LEFT, &width, &height);
    memset(frame, 0, (size_t)width * height * gspGetBytesPerPixel(gfxGetScreenFormat(GFX_TOP)));
    gfxFlushBuffers();
    gfxScreenSwapBuffers(GFX_TOP, false);
}
