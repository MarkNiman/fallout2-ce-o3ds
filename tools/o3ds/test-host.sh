#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
python3 -m unittest discover -s tools/o3ds -p 'test_*.py' -v
bash tests/o3ds_host/run-audio-fast-mix-linux.sh
bash tests/o3ds_host/run-render-linux.sh
bash tests/o3ds_host/run-visual-filter-linux.sh
bash tests/ctr_performance/run-alpha7-host-tests.sh
bash tests/ctr_performance/run-alpha8-host-tests.sh
