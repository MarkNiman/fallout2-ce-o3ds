# Compare runs on the PC

For v0.2 automatic sessions, use the [PC CSV files](SUITE-PC.md) to compare individual UDP trials. The JSON stores each row in `trials` in the order defined by `trial_fields`. This summary reads the top-level metrics only.

Copy the console's `run-*.json` files into a local `results` folder. In the
extracted ZIP, use `py -3 summary.py`. From the source benchmark directory
run the following in PowerShell with Python 3.

```powershell
py -3 host/summary.py
py -3 host/summary.py .\results | Set-Content -Encoding utf8 summary.tsv
```

On Linux use `python3 host/summary.py ./results`. The directory argument defaults
to `./results`. Only direct children matching `*.json` are read. Output is
tab-separated, one line per build, mode, model ID, metric and unit. Each
successful report contributes one sample per metric it contains. Columns
`n`, `median`, `min` and `max` describe those samples. Power time series stay
in the original reports. Warnings go to stderr. Exit codes are 0 for at least
one usable report, 1 for no usable reports and 2 for invalid arguments.

Keep distinct consoles, settings, test locations and unidentified builds
in separate folders. A model ID identifies a console type, not an individual
device. Missing model IDs are grouped as `unknown`. Avoid duplicate copies
of the same run. For comparisons use at least three runs per condition.
