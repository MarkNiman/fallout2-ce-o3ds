# PICA200 stereo comparison

On a 3DS, put the slider at a comfortable nonzero position before starting.
Keep it fixed, face the console straight on, and leave the lid open.
The top display pans over an isometric floor and amber beacons. The second
phase draws distinct left and right images with a fixed two-pixel disparity
per layer, in opposite directions for the floor and beacons. This compares
one pass with two passes even with the physical slider down. In that case the
user cannot visually verify depth. `stereo_slider` records the slider fraction
at the transition. Stop with **B** if needed.

Each mode replays the same motion with 465 floor tiles and 56 beacons per eye,
all drawn from one procedural RGBA8 atlas. There are 24 warm-up frames and
240 measured frames per mode. One extra unmeasured submission allows the
last measured queue to finish. Initialization, atlas generation and writing
the report are outside the measurement.

| Metric | Interpretation |
| --- | --- |
| `mono_hz`, `stereo_hz` | Frame-loop iterations per second, VBlank-limited. A stereo pair counts once. |
| `mono_p95`, `stereo_p95` | Nearest-rank p95 of intervals in ms between successful blocking frame begins, including input polling and synchronization. |
| `mono_cpu`, `stereo_cpu` | Mean citro3d frame processing time, ms. This is elapsed time building commands, not CPU utilization. |
| `mono_gpu`, `stereo_gpu` | Mean citro3d drawing time, ms, measured through queue completion including transfers. |
| `stereo_gpu_ratio` | Mean stereo drawing time divided by mean mono drawing time. |

Two runs can show the same VBlank-limited rate while their GPU times differ.
Repeat at least three times under the same conditions. Discard runs interrupted
by HOME or sleep. This synthetic scene measures the cost of drawing a second
eye for this batch, not the port's frame rate or its software rendering costs.

See [citro3d's queue and timers](https://github.com/devkitPro/citro3d/blob/master/source/renderqueue.c)
and [citro2d's sprite API](https://github.com/devkitPro/citro2d/blob/master/include/c2d/base.h).
