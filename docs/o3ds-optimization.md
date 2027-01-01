# Old 3DS LL / XL optimization — experimental fork

**Modification notice:** This is a non-commercial, personal-use modified fork of
Nookitlicious/fallout2-ce-3ds, based on mod-support at
c662bc2ae7248b93d97e6b5be88b767e27c23201. Existing notices and the Sustainable
Use License remain in force. No commercial game archives or save files belong
in this repository. Obtain game data separately from a legitimate copy.

## Target and rules
- Primary hardware: Old Nintendo 3DS LL/XL (SPR-001), stock clocks, CIA extended
  80 MiB application mode; do not assume New 3DS clocks or memory.
- Preserve game state, script and audio timing, ABI, input, save compatibility,
  dual-screen functionality and the original rendering fidelity by default.
- Isolate each optimization and provide compatibility switches where useful.
- Baseline: upstream commit above. Keep unmodified mod-support as recovery.
- Do not use the upstream automatic updater on experimental builds: it may
  replace the modified application. Before packaging a distributable test CIA,
  review title ID, version and updater isolation; do not overwrite an existing
  installation without backup/explicit approval.

## O3DS-001 — audio fast mixer (experimental)

The audio callback used to pass one PCM frame to SDL_AudioStreamPut/Get and
SDL_MixAudioFormat per iteration. When the negotiated destination is native S16
stereo and the voice has the same sample rate, we now:
- Mix S16 stereo directly from its source buffer.
- Expand S8/S16 mono or S8 stereo to S16 stereo in blocks of up to 256 frames.
- Retain SDL_MixAudioFormat for volume, accumulation and saturation.
- Preserve frame-aligned source position, circular-buffer wrap and stop status.
- Use the original SDL stream for unequal rates, unusual formats, misaligned
  buffers/positions or explicit compatibility mode.
- Log the negotiated audio spec using the existing stage logger on initialization.

No audio asset is used by the synthetic tests. No change to device rate, buffer
size, software volume, gameplay timing or other platforms. The existing
resampler tail/seek behavior and buffer writer synchronization are **not**
fixed in this patch; they require separate work.

Emergency A/B switch: with the application closed, create the empty file
`sdmc:/3ds/fallout2/o3ds-audio-compat.flag`. Restart to use the original mixer.
Remove the flag and restart to enable eligible fast mixing.

### Host results

Run from the repository root on Linux (g++, SDL2 runtime required):

```sh
bash tests/o3ds_host/run-audio-fast-mix-linux.sh
```

Tested with SDL2 2.32.4, g++ C++17, UBSan/bounds. Results:

```
PASS: 5184 synthetic callback comparisons (exact PCM, cursor, status)
SDL mix calls in this corpus: 895360 legacy -> 140288 fast
Long mono S16 voice: 1024 legacy mix calls -> 4
Long stereo S16 voice: 1024 legacy mix calls -> 1
```

This is an operation-count comparison, not FPS or application CPU timing.
It covers 8/16-bit PCM, mono/stereo, looping/non-looping, different volumes,
multiple callback sizes, starting positions and saturation. It exercises the
fast-path helper against the real host SDL2 single-frame converter; the 3DS
callback integration and target SDL2 build still need device validation.

## Hardware A/B protocol

Before test installs, back up the current app and saves; retain all commercial
game data outside source and release artifacts. Record exact build ID, console
model, output audio spec, game/mod and reused save. Test the same build with
compat flag present then absent, restarting each time. Run each case three times.

Enable the existing optional profiling flags under `sdmc:/3ds/fallout2/`:
`o3ds-gameplay-profile.flag`, `o3ds-render-profile.flag`,
`o3ds-load-profile.flag`. Preserve each run's CSV logs before relaunch (some
are reset). Compare median and p95/p99 timings where individual samples exist;
aggregates cannot establish p95/p99. Add dedicated audio callback counters and
timings in a later patch. Do not infer display FPS from loop counts alone.

- [ ] main menu music and sound effects (60 s)
- [ ] load same save and move through the same location (60 s)
- [ ] simultaneous ambient sound, UI and footsteps
- [ ] dialogue, combat effects, repeated short effects
- [ ] pause/resume, map transition, save/load, exit; no new glitches/hangs
- [ ] compare same-rate fast path with compat flag in both configurations
- [ ] compare profiler logs against baseline and record real hardware results

## Roadmap
| ID | Change | Status |
|---|---|---|
| O3DS-000 | Baseline performance measurements on SPR-001 | Hardware pending |
| O3DS-001 | Same-rate PCM block/direct mix | Host tests pass; cross-build and device pending |
| O3DS-002 | Audio callback timing and safe buffer write synchronization | Planned |
| O3DS-003 | Correct GPU transfer statistics, high-resolution timings | Planned |
| O3DS-004 | Independently updated game/HUD texture regions | Planned |
| O3DS-005 | Incremental art cache and static floor cache | Planned |
| O3DS-006 | Stateful ACM decoder and measured storage improvements | Planned |
| O3DS-007 | A/B compiler flags, memory budgets and regressions | Planned |
| O3DS-008 | Native stereoscopic 2.5D on the top display (shared atlas, single simulation) | Planned; design reviewed, hardware pending |

**O3DS-008:** [stereoscopic rendering design and staged acceptance plan](o3ds-stereoscopic-3d.md).
Prototype only after the performance baseline (000) and corrected GPU profiling
(003). Keep 2D as the default; meaningful scene depth is a separate gate from
successful dual-eye output. Coordinate with texture-region (004) and floor-cache
(005) work to avoid duplicate conversions/uploads or competing cache changes.

Acceptance is device-measured performance without audio, gameplay, graphics,
input or save regressions. No promise of 30 FPS until tested.
