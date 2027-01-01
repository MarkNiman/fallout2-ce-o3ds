#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
for module in workloads report; do
    "${CC:-cc}" -std=c11 -D_POSIX_C_SOURCE=200809L -DBENCH_HOST -Wall -Wextra -Werror -O2 \
        -Iinclude "source/$module.c" "tests/test_$module.c" -lm -o "$work/$module"
    "$work/$module" "$work"
done
"${CC:-cc}" -std=c11 -D_POSIX_C_SOURCE=200809L -DBENCH_HOST -Wall -Wextra -Werror -O2 \
    -pthread -Iinclude source/rxengine.c tests/test_rxengine.c -o "$work/rxengine"
"$work/rxengine"
python3 -B - "$work" <<'PY'
from pathlib import Path
import json
import sys
sys.path.insert(0, "host")
import lab
import summary
files = sorted(Path(sys.argv[1]).glob("*.json"))
assert len(files) == 3
ok, bad, cancelled = [json.loads(p.read_text()) for p in files]
assert all(lab.report_ok(d) for d in (ok, bad, cancelled))
assert summary.load_report(files[0])[0] == ("host", "local", "unknown")
assert ok["schema"] == 1 and ok["model_id"] is None and ok["status"] == "ok"
assert ok["metrics"]["cpu.int32"] == {"value": 123.5, "unit": "Miter/s"}
assert ok["power"][0]["pcb_C"] is None and ok["power"][0]["charging"] is None
assert ok["power"][1]["percent"] == 82.5 and ok["power"][1]["charging"] is False
assert bad["status"] == "incomplete" and len(bad["errors"]) == 3
assert bad["errors"][-1] == 'escape: line\n"quoted"\\'
assert cancelled["status"] == "cancelled" and cancelled["truncated"]
print("JSON round trip, error handling and unique filenames passed")
PY
python3 -B -m unittest discover -s tests -p 'test_*.py' -v
