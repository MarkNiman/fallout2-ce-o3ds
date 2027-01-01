# Copy the benchmark and reports over Wi-Fi

Use Python 3.9+ on a trusted private LAN. FTPD provides unencrypted,
anonymous access to the SD card. Do not forward the port. Close the benchmark
and Homebrew Launcher before opening FTPD from the HOME Menu. Keep the lid
open, check that FTPD shows port 5000, and replace the example address below
with the console's current private IPv4 address.

## Upgrade a working copy

Extract the new ZIP into a fresh directory. In PowerShell in that directory
run

```powershell
py -3 lab.py update 192.168.1.37
```

Use `update` only for the existing `/3ds/o3ds-bench/o3ds-bench.3dsx`.
The helper reads the installed file and recognizes the original build
40988629 by SHA-256, or another build by its embedded Old 3DS Lab title.
This check prevents accidental replacement of unrelated programs. A title
does not prove who built the binary. Both files must fit within 8 MiB each.
Identical copies are left alone.

After uploading and checking the new file, the helper verifies that the
installed file is unchanged, moves it to `previous-<token>.bak`, activates
the new copy and reads it back. Keep the backup until the new build works.
Reports stay in place. If activation fails and the target is empty, the
helper attempts to restore the verified backup. If the connection drops,
reconnect and inspect the printed names before retrying. If the app is
missing, rename the matching backup to `o3ds-bench.3dsx`. If the app
exists, preserve both files until you have checked which build is active.

## First installation

For an empty destination, run

```powershell
py -3 lab.py install 192.168.1.37
```

The script checks the header of the adjacent `o3ds-bench.3dsx` and its
SHA-256 entry if `SHA256SUMS` is present. Use a trusted build. If using a
source checkout, run `py -3 tools/o3ds/bench/host/lab.py` with the same
arguments from the repository root after building. The script also searches
`tools/o3ds/bench/build/` for the binary.

Only `/3ds/o3ds-bench/` is used on the SD card. The installer uploads a
unique `stage-*.part`, reads it back, checks every byte and renames it to
`o3ds-bench.3dsx`. It refuses an existing target. Use `update` for upgrades.
Avoid simultaneous FTP clients during either operation because
FTP has no atomic rename-if-absent guarantee. An interrupted upload may
leave the named staging file for manual inspection.

## Collect reports

Close FTPD, start the benchmark via Homebrew Launcher and complete a run.
Run `suite.py` for automatic measurements or `network.py` for a single
[Network](NETWORK.md) session while the selected test is listening.
After the report is saved, exit to the HOME Menu, open FTPD again and run

```powershell
py -3 lab.py fetch 192.168.1.37
py -3 summary.py
```

The helper copies only `run-<digits>-<two digits>.json` reports to
`results/` under the current working directory. The listing is limited
to 256 KiB and each report to 128 KiB. Schema 1 reports include incomplete
and cancelled runs for inspection. The [summary](SUMMARY.md) excludes those
runs. Existing local names are skipped. Use a fresh working directory or
archive old results first if names collide. Fetch leaves the SD files intact.
Close FTPD when done.
