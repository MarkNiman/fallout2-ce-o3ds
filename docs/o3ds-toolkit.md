# Old 3DS development toolkit

Target: Old Nintendo 3DS XL/LL (SPR-001). Experimental non-commercial port
modifications only; no original game data is included in tool outputs.
Use a legally obtained copy of Fallout 2. The existing port's license applies.

## Standalone hardware benchmark

[Old 3DS Lab](../tools/o3ds/bench/README.md) runs without game assets or
SDL2. Use it on the target LL/XL for CPU, memory, SD, PICA200 stereo,
network and battery measurements. The separate **Old 3DS hardware benchmark**
workflow produces the Homebrew Launcher app and the Python tools for Windows.
The [v0.2 automated Wi-Fi suite](../tools/o3ds/bench/SUITE-PC.md) runs
control transfers and paired UDP trials with one start on the console.
Use the game's own traces to validate optimization decisions.

## Build and test

From a Linux host with Git, Docker and sufficient free disk space:

```sh
git clone -b o3ds/audio-fast-mix https://github.com/MarkNiman/fallout2-ce-o3ds.git
cd fallout2-ce-o3ds
bash tools/o3ds/build.sh --docker
```

Docker uses the [official devkitPro devkitARM image](https://hub.docker.com/r/devkitpro/devkitarm).
It builds makerom 0.19.0 and bannertool 1.2.3 from fixed source commits.
The default image tag is mutable; use O3DS_BASE_IMAGE=devkitpro/devkitarm@sha256:<digest>
to pin an independently verified base image. The compiler, package versions and
built image ID are recorded in BUILD-INFO.txt. Builds use a committed Git snapshot,
not uncommitted changes, and do not clean the user's working directory.
Do not put game data into the Git repository.

For a native Linux environment already configured with
[devkitPro](https://devkitpro.org/wiki/Getting_Started), devkitARM, 3ds-dev,
3DS SDL2, zlib, libcurl, mbedTLS and the two host-side packagers, use
`bash tools/o3ds/build.sh --native`. See the Dockerfile for the exact
packager source revisions. O3DS_JOBS controls parallelism (default 2).
Both modes produce o3ds-artifacts/<commit>/ containing CIA, 3DSX,
debug ELF, license, build information and SHA256SUMS.
The host suite is `bash tools/o3ds/test-host.sh`; on Ubuntu install
g++, Python 3, zlib1g-dev and libsdl2-2.0-0.
GitHub Actions configuration builds and tests pushes on o3ds/* branches and
uploads the artifacts, not public releases. Fork Actions may need to be enabled
by the owner. A successful build does not establish compatibility with real hardware.

## Transfer from Android / Termux

Install Python and Git in Termux if not already installed: `pkg install python git`.
Clone the same branch above. Download the matching CI artifact onto your phone,
extract it into a folder, and keep SHA256SUMS beside the CIA or 3DSX. This tool
does not need a computer, a card reader, or Python packages from pip.
Use Termux storage permission if your download is in shared Android storage.

Open FTPD on 3DS and keep it open; phone and console must be on the same trusted
Wi-Fi. Substitute the current IP shown by FTPD (example from this console):

```sh
python tools/o3ds/console.py --host 192.168.1.37 stage /path/to/fallout2-o3ds-test.cia
```

The tool checks the local SHA-256 and file header, transfers to /cias/*.part,
reads the uploaded bytes back and checks SHA-256 before renaming. It does not
install the CIA. It refuses to overwrite an existing file. A failed transfer
can leave a .part file; inspect/remove it manually before retrying. With a 3DSX
the destination is /3ds/fallout2-o3ds-test/fallout2-o3ds-test.3dsx.
FTP is unencrypted: do not use a public or untrusted network.

**Before installing:** back up saves, configuration and game data. Experimental
CIA uses a different UniqueId (0xDA3A6) from upstream (0xDA3A5); check that
there is no existing title with that ID before using FBI. The test and original
port still share /3ds/fallout2/ data and saves. Upstream automatic and manual
update checks and downloads are disabled in the toolkit-built test version.
These protections do not make test builds risk-free. Never modify NAND using
these tools; they only manipulate the specified SD paths.

## Performance measurements

Enable markers with the game closed and FTPD open:

```sh
python tools/o3ds/console.py --host 192.168.1.37 profiles enable
python tools/o3ds/console.py --host 192.168.1.37 audio-mode legacy
# Or select fast to remove the legacy audio compatibility marker.
python tools/o3ds/console.py --host 192.168.1.37 audio-mode fast
```

Run a reproducible scenario, exit the game normally, re-open FTPD, collect:

```sh
python tools/o3ds/console.py --host 192.168.1.37 collect o3ds-profiles/baseline
python tools/o3ds/profile-report.py o3ds-profiles/baseline
# After the candidate run, collect into a new directory and compare:
python tools/o3ds/profile-report.py o3ds-profiles/baseline o3ds-profiles/candidate
python tools/o3ds/console.py --host 192.168.1.37 profiles disable
```

Collect only known profile CSV filenames; saves and other files are excluded.
The game appends some profile logs across sessions: archive previous logs and
manually move them out of the game directory before starting a new measurement.
The script does not erase logs. Compare the same build settings, save, scene,
duration, display mode and audio settings. Run at least three repeats.
Render calls are not physical display FPS; gameplay loop frequency is also not
necessarily display FPS. Interval sums cannot yield frame-time percentiles.
Load/menu p95 is a nearest-rank statistic across recorded discrete samples.
Graphics CSV is collected for separate manual analysis. Profiling adds overhead.

## Crash diagnosis

Keep the matching unstripped ELF and the commit SHA. Given PC and LR addresses
from an application crash (not an unrelated ARM9/GodMode9 crash):

```sh
bash tools/o3ds/symbolize.sh /path/to/fallout2-o3ds-test.elf 0x00123456
```

This needs devkitARM addr2line; addresses must belong to the matching ELF and
its linked address space. A photo of the crash can supplement the symbols.

The baseline render upload counter counts only converted rows, so it can miss
overlay-only transfers; do not interpret it as every hardware upload.
