#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
"${CXX:-g++}" -std=c++17 -O2 -Wall -Wextra -Werror \
    -fsanitize=undefined,bounds -fno-sanitize-recover=all \
    -I src tests/o3ds_host/test-audio-fast-mix.cc -ldl -o "$tmp/test"
"$tmp/test"
