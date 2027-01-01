# O3DS-008 — native stereoscopic 2.5D rendering

Status: **planned / source audit complete / not implemented**.
Target: Old Nintendo 3DS LL/XL (SPR-001), stock clocks, 400 × 240 per eye.
Reviewed fork revision: `977b394c817c5ba06c30689a28c362da3abfb7c5`.
Goal: improve the perception of space and separation of existing artwork, not
invent detail or increase the output resolution. Keep game assets separate
and use only synthetic fixtures in repository tests. Keep 2D default and
preserve the existing renderer, saves, gameplay, input and audio.

## 1. Source audit and opportunity

- [ctr_gfx.cc](../src/platform/ctr/ctr_gfx.cc): `ctr_gfx_init` explicitly calls
  `gfxSet3D(false)`, creates top RGB8/DEPTH16 and bottom RGB8/DEPTH16 targets.
  `ctr_gfx_reinit` recreates the left target; `ctr_gfx_exit` deletes linked
  targets to drain the queue without waiting on a VBlank during HOME suspend.
- [svga.cc](../src/svga.cc): `renderPresent` calls `ctr_gfx_draw(gSdlSurface)`;
  game output is a single 8-bit paletted SDL surface. The cursor and overlays
  can already be composited into it. Do not infer semantic depth from final RGB.
- `CtrRenderRows` in [ctr_render_rows.h](../src/platform/ctr/ctr_render_rows.h)
  converts changed rows into one 1024 × 512 RGB8 staging atlas. The atlas
  is 1,572,864 bytes (1.5 MiB); its VRAM copy is another 1.5 MiB.
  An accepted dirty update currently transfers the entire atlas; it is not
  a partial GPU upload. The second eye must reuse that VRAM texture.
- `drawRects` contains both screens, many early returns and a single
  `finishRender` per path; `drawAchievementPopup` directly selects the
  top target. Factor out a once-per-frame presentation description or small
  top-screen draw function rather than running `drawRects` twice. Keep the
  bottom pass single and the overlay depth neutral.
- `captureScene`/duplicate-frame suppression tracks gameplay crop/mode,
  but not stereo state. Slider, eye policy, depth cache changes, palette,
  zoom, target recreation, and resume must invalidate the appropriate output.
- [ctr_rectmap.cc](../src/platform/ctr/ctr_rectmap.cc) maps, swaps and zooms
  viewport and combined UI. Enable only when the field is on the top screen.
  Keep coordinate mapping and logical/center-eye hit tests unchanged.
- [tile.cc](../src/tile.cc), `tileRefreshGame`: floor -> pre-roof objects ->
  roofs -> post-roof objects. [object.cc](../src/object.cc), `_obj_render_object`
  and `objectDrawOutline`, produce lit, masked, transparent and blended pixels
  directly in shared window buffers. [window_manager.cc](../src/window_manager.cc)
  and [mouse.cc](../src/mouse.cc) perform further compositing. A second draw of
  the final image can move a flat plane but cannot recover hidden surfaces,
  distinguish a wall from the floor or move a baked cursor independently.

SDK reference: [devkitPro stereoscopic_2d sample](https://github.com/devkitPro/3ds-examples/tree/master/graphics/gpu/stereoscopic_2d)
uses both top-eye targets, the physical slider and opposite horizontal offsets.
[libctru gfx.h](https://github.com/devkitPro/libctru/blob/master/libctru/include/3ds/gfx.h)
documents stereo/wide mutual exclusion; [os.h](https://github.com/devkitPro/libctru/blob/master/libctru/include/3ds/os.h)
exposes `osGet3DSliderState()`.
[Citro3D renderqueue.h](https://github.com/devkitPro/citro3d/blob/master/include/c3d/renderqueue.h)
and [renderqueue.c](https://github.com/devkitPro/citro3d/blob/master/source/renderqueue.c)
expose per-eye target linking, frame timing and transfers of used targets.
[libctru gfx.c](https://github.com/devkitPro/libctru/blob/master/libctru/source/gfx.c)
currently reserves double-width storage for the top screen buffers even in 2D.
Check the actual SDK versions recorded in BUILD-INFO before relying on those
implementation details. [3dbrew hardware](https://www.3dbrew.org/wiki/Hardware)
documents the 6 MB VRAM and limited Old-model CPU.

## 2. Alternatives and decision

| Technique | CPU | GPU / memory | Fidelity | Decision |
|---|---|---|---|---|
| Two full software renders (shift camera, recalculate scene) | repeats costly sprite/light/blend work | two atlas conversions/uploads | may still lack per-sprite depth | reject for Old model |
| Flat plane from shared atlas, horizontal displacement only | a few vertices/uniforms | one extra top-eye draw/transfer | only one plane | plumbing/calibration, not final feature |
| Coarse continuous textured mesh from existing atlas | small geometry update only | extra top-eye draws, no second atlas | approximate depth; cannot recover occluded pixels; bends tall sprites | optional bounded experiment, not ship by default |
| Depth-separated cached background + selected opaque foreground patches | bounded capture/caching, no second world render | small atlas/geometry plus right output | actual binocular separation of eligible objects | preferred meaningful-depth prototype |
| Replace the whole painter with GPU-sprite render queue/depth atlas | extensive engine migration, CPU/cache costs uncertain | potentially many texture state changes/VRAM pressure | potentially richer depth | research only after bounded prototype |

**Selected path:** A -> B -> C, with a strict performance gate at each stage.
Use the GPU to submit a second view of the same already-prepared data, not the
ARM11 to run a second engine render. Do not run a CPU image warp, per-pixel
depth reconstruction or ML model. The effect is optional; don't sacrifice
stable 2D for a larger disparity.

## 3. Stage A — transport and flat-plane calibration

1. Add an isolated stereo state/policy helper (host-testable) and a feature
   toggle. Default off; proposed safety marker `o3ds-stereo-off.flag`, plus
   existing `graphics-safe.flag` as hard disable. No changes to upstream
   builds, other platforms or persistent game state.
2. On 3D-capable models only and non-wide output, allocate a 240 × 400 right
   render target on demand, link it to `GFX_TOP, GFX_RIGHT` using verified
   RGB8 transfer flags. Start with matching existing format; investigate a
   color-only right target if depth test/writes are disabled and state
   restoration is proven. Keep the existing left/depth path otherwise.
   One stereo frame = one C3D_FrameBegin/End, left top, right top, bottom once.
   No gfxInit/gfxExit or changes to SDL ownership.
3. Read the physical `osGet3DSliderState()` in the presentation path; clamp
   to [0, 1], quantize to 16 or 32 levels and submit when the level changes.
   Treat a zero slider as mono; skip right pass and transfer altogether.
   Use hysteresis near zero only if hardware measurements justify it, and
   preserve exact zero. Delay enabling stereo until valid right content can
   be presented. Disable before showing mono-only content; synchronize
   changes at frame boundaries, never mid-frame or by restarting gfx.
4. Use synthetic colored shapes first; test a single textured plane with
   symmetric offsets in actual 400-pixel screen coordinates, not source
   pixels. Define signed total disparity d = xLeft - xRight, with
   xLeft = x + d/2 and xRight = x - d/2. Positive d => in front,
   negative d => behind, zero => screen plane. Verify sign on hardware.
   Clip via a symmetric common crop / small overscan using valid atlas
   coordinates; no sampling adjacent HUD, texture wrap or blank edge gaps.
   Limit initial full L-R separation to 0–4 pixels (max +/-2 per eye);
   experiment up to 8 pixels only after comfort checks.
5. Game calibration may move the whole top field, including baked cursor;
   treat it only as a development test, not a shippable meaningful-depth
   mode. Normal HUD, achievement popup, dialogue, movies, pause, loading,
   debug overlay, map menus, touch UI and swapped-screen layouts use
   the unchanged mono path until individually validated.
6. Preserve the optimized no-change heartbeat; stereo state and slider
   must force a redraw without forcing an atlas upload. Do not automatically
   throttle the game loop or change vSync behavior. Drain/delete the right
   linked target consistently with current cleanup. Manage rapid toggles,
   allocation failure, HOME/resume, close and reinit without stale eyes or
   repeated allocation attempts. Retain a cached right target across short
   menu transitions only if measured VRAM headroom permits; release on a
   clean exit or stable disabled state without reallocation thrash.

Stage A establishes transport correctness and performance only. A uniform
shifted picture is not internal scene depth.

## 4. Stage B — inexpensive depth experiment

Optional: on an unobstructed map view with no text/cursor baked into the
experimental portion, try a continuous 8–16 strip triangle mesh sharing
the same texture. Derive a shallow ground-plane disparity gradient from
projected map coordinates (not pixel brightness), use continuous shared
vertices at strip boundaries, zero disparity near protected edges.
The mesh samples the same atlas; no extra full frame conversion, no CPU
resampling and no additional full-resolution depth map. Compare against A
and original 2D. Vertical tall sprites still follow ground bands incorrectly;
a mesh on a flattened scene cannot correctly restore disoccluded pixels.
Reject this mode for normal gameplay if it introduces bending, ghosting,
uncomfortable depth, cursor distortion or visible seams. Prefer a no-op
if safe scene boundaries cannot be identified. Do not spend time polishing
a fake depth effect at the expense of C.

## 5. Stage C — bounded semantic 2.5D (meaningful-depth milestone)

Start with a **small selected set of opaque, static objects** on the top map
view; do not immediately split the entire engine. Keep the existing software
painter authoritative for game logic, save thumbnails, hit tests and 2D.

- Extract conservative depth tags from the existing tile/object draw calls
  (elevation, projected tile anchor, painter order, object role), not from
  RGB brightness. Use fixed-point/quantized disparity classes. Initially
  establish neutral field/ground, slightly raised selected props, neutral
  UI and cursor. Expand to walls/actors/roofs only when correct ordering
  and background reconstruction are established. Elevation/anchor do not
  encode full 3D geometry; never equate map elevation to a physical z-buffer.
- Prototype a bounded backing cache for selected foreground patches:
  capture valid background pixels before the chosen opaque sprite is painted,
  including the disparity guard band; preserve exact lit foreground color
  and an explicit coverage mask from the actual clipping/blit. Keep the
  authoritative normal atlas intact. Build a separate compact GPU patch
  atlas containing the background replacement and masked foreground; draw the
  backing region over the original sprite before shifting the foreground
  in each eye. Otherwise the unshifted original remains visible as a ghost.
  Verify equality at zero disparity (prefer existing mono path at zero).
- Capture only patches whose draw is safe: no overlapping later painter
  writes in the displaced guard region, no translucent blends, roof masks,
  animated visibility changes, outlines, text, cursor or overlapping patches
  until supported explicitly. Invalidate on scroll, zoom, palette/light,
  dirty rectangles, object motion, map/elevation, UI changes and cursor
  overlap. If a patch isn't valid in this frame, don't apply it; fall back to
  the canonical flat scene for both eyes, not mismatched eye layers.
  A conservative implementation may reject most dynamic patches; measure
  coverage in actual scenes before expanding scope.
- Reuse fixed-size scratch buffers, compact texture atlas and bounded command
  list; batch by sampler/texture only **within safe original painter order**.
  PICA200 shader/fixed-function path draws textured quads and masks. Use
  explicit alpha, not a transparent palette color guess or simple RGB
  difference. Handle palette-dependent lighting and blending in the original
  CPU path; don't change blending tables. Avoid per-frame malloc/new, GPU
  state churn, frequent synchronous tiny uploads and cached raw art pointers.
  If data cannot be safely invalidated or GPU backfill is more costly than
  the benefit, stop and reconsider after O3DS-004/005.
- Ensure UI/text and cursor remain at zero disparity. For overlays baked into
  the main atlas either exclude their protected area from all displaced patches,
  explicitly composite after both eye passes, or disable stereo in that mode.
  Preserve input mapping; no hit tests per eye.
- Stereo frames: prepare texture once -> draw canonical base in each eye ->
  replace valid background patches -> masked foreground shifted by per-object
  disparity -> neutral overlays -> bottom once -> one FrameEnd. Consider
  genuine floor cache (O3DS-005) to expand coverage later. Do not simulate or
  rasterize the entire 640 × 480 software game twice.

For a release candidate require visibly different depth for at least two
scene elements without obvious holes, double images, distorted sprites or
wrong occlusion. A purely tilted/shifted card is not completion of O3DS-008.

## 6. Quantitative budget (estimates, not measured speedups)

Full native frame areas: top 96,000 pixels, bottom 76,800 pixels. One extra
top eye adds 96,000 output pixels, i.e. 55.6% over 172,800 in the two-screen
mono case. This is just the nominal pixel area, not actual GPU cost or FPS;
overdraw, output transfers, filters and GPU queues matter.

- Extra RGB8 eye color target: 400 × 240 × 3 = 288,000 B (281.25 KiB).
  Matching DEPTH16 adds 192,000 B (187.5 KiB), total 468.75 KiB raw.
  Actual SDK alignment/allocator overhead can be larger. RGB8 color-only
  is a candidate optimization after state correctness. No format downgrade
  without side-by-side quality tests.
- One extra RGB8 display transfer per stereo submitted frame is 288,000 B
  nominal (~8.64 MB/s at 30 submissions/s); not a measured bus utilization.
  Do not allocate a second 1.5 MiB full game atlas or full CPU RGB surface.
  Distinguish render-target VRAM from screen buffers; the inspected libctru
  preallocates wide-size top storage, so measure real increments, not a
  blanket additional two full buffers claim.
- Initial target budget: right target + scratch/patch atlas <= 768 KiB
  incremental peak VRAM including allocator overhead (measure), <= 512 KiB
  extra linear/heap scratch. E.g. 256 × 256 RGBA8 is 256 KiB;
  use smaller/packed tiles if depth and alignment consume headroom.
  Never start if insufficient free VRAM/linear heap, including during
  transitions, fragmented memory and load/save. Enforce bounded allocations.
- Provisional acceptance goals: off = no extra upload/right draw, <= 2%
  CPU/frame-time regression within measurement noise; A = <= 10% median
  frame-time overhead and <= 15% p95 overhead; B/C = <= 15% median and
  <= 20% p95 overhead relative to matched 2D, no increased audio underruns
  or new slow/hung frames. Also target <= 1 ms additional CPU preparation
  per submitted stereo frame on a representative Old model. These are
  budgets to test, not performance claims or a universal FPS guarantee.
  If A fails, optimize O3DS-003/004 before extending C. If C fails, reduce
  patch count/area, eliminate redundant uploads and use single-texture
  filtering first; if still outside budget, keep mode experimental/off.
- No blanket FPS limit, no changed audio sample rate, no New3DS clock/L2
  requirement. Reduce *optional* stereo complexity before lowering quality.
  An adaptive fallback should explicitly return to mono, not silently
  freeze the right eye or alternate mismatched frames.

## 7. Instrumentation, tests and DoD

Dependencies: O3DS-000 real baseline, O3DS-003 correct GPU transfer counts
and timing; O3DS-004 texture regions + O3DS-005 floor cache before expanding
semantic coverage; preserve O3DS-001 audio gains.

Proposed `o3ds-stereo-profile.csv` (extend console.py allowlist and
profile-report.py explicitly, do not collect game data): individual sampled
frame records with build, mode, quantized slider, submitted eyes, top/bottom
draws, palette conversion and atlas/patch uploads and bytes, CPU prep/submit
time, GPU draw/transfer timing, skipped presentation, VRAM/linear high-water
marks, patch coverage and fallback reason. Filter counters by submitted
frames, relate GPU samples to completed previous frames as required by the
SDK; use high-resolution ticks and Citro3D completion timings. No per-frame
SD writes: bounded RAM ring then flush at controlled points. Report p50/p95/p99
only for actual individual measurements, not interval sums. Count actual
right/left submissions separately from vblank and gameplay-loop rate.

Host tests: synthetic rectangles/strips/masks only; sign, slider 0, clamp,
quantization, invalid values, clipping and crop guards; zero-depth equality;
canonical source not mutated; layer-order/patch overlap rejection, resource
budget/failure and stale-cache invalidation; state transitions and single
bottom pass. On device: inspect both eye images from synthetic fixtures for
sign/coverage/neutral UI; photo/subjective comfort tests at normal viewing
position, not claims of added image resolution.

SPR-001 A/B/C protocol: exact same test build, game/mod, save, map, display
crop, audio mode, filters and stock clocks; off / slider zero / moderate /
max permitted strength, 3+ repeat runs with >=60 s steady-state samples.
Include open map, dense town, interior/roof, scrolling/zoom, busy combat,
cursor movement, dialogue, inventory, loading/fades, screen swaps,
HOME/resume, repeated rapid slider changes, restart and 2D rollback.
Use known stress paths and same input route; retain CSV and build metadata.
Reject regressions in gameplay, input, save/load, audio, UI, color,
visibility, VRAM allocation, resume, exit and comfort. Screen capture or
comparison artifacts must not redistribute protected game data.

Completion requires: 3D slider functioning; zero extra stereo draws when off;
actual semantic disparity in gameplay; both eyes correct on hardware;
measured budgets pass or user explicitly approves a revised performance
trade-off; compatibility marker works; no regressions; clear tested modes
and limits documented. Keep feature opt-in until verified on the target.
