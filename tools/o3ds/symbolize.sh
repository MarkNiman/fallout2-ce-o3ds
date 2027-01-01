#!/usr/bin/env bash
set -euo pipefail
[[ $# -ge 2 ]] || { echo "Usage: $0 exact-build.elf 0xPC [0xLR ...]" >&2; exit 2; }
elf="$1"; shift
test -s "$elf"
for addr in "$@"; do
    [[ "$addr" =~ ^0x[0-9a-fA-F]+$ ]] || { echo "Invalid address: $addr" >&2; exit 2; }
done
tool="${DEVKITARM:-${DEVKITPRO:-/opt/devkitpro}/devkitARM}/bin/arm-none-eabi-addr2line"
"$tool" -a -f -C -i -e "$elf" "$@"
