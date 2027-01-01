#!/usr/bin/env bash
# Internal: run only against an isolated git archive, never the user's SD or worktree.
set -euo pipefail
[[ "${O3DS_ISOLATED_BUILD:-}" == 1 ]] || { echo "Use tools/o3ds/build.sh (isolated build)" >&2; exit 2; }
cd "$(dirname "$0")/../.."
export DEVKITPRO="${DEVKITPRO:-/opt/devkitpro}"
export DEVKITARM="${DEVKITARM:-$DEVKITPRO/devkitARM}"
export PATH="$DEVKITARM/bin:$DEVKITPRO/tools/bin:$PATH"
for tool in arm-none-eabi-g++ make tex3ds picasso 3dsxtool makerom bannertool; do
    command -v "$tool" >/dev/null || { echo "Missing build tool: $tool" >&2; exit 2; }
done
for lib in SDL2 ctru citro2d citro3d curl mbedtls mbedx509 mbedcrypto z; do
    found=0
    for root in "$DEVKITPRO/libctru/lib" "$DEVKITPRO/portlibs/3ds/lib" "$DEVKITPRO/portlibs/armv6k/lib"; do
        if [[ -f "$root/lib$lib.a" ]]; then found=1; break; fi
    done
    [[ "$found" == 1 ]] || { echo "Missing target library lib$lib.a" >&2; exit 2; }
done
[[ -s os/ctr/updater-ca.pem ]] || { echo "Missing tracked CA bundle" >&2; exit 2; }
# Some upstream targets are generated in these directories without order-only
# prerequisites. Create them before parallel make.
mkdir -p build romfs/gfx o3ds-dist
make -f Makefile.ctr -j"${O3DS_JOBS:-2}" \
    UPDATE_DISABLED=1 UPDATE_LAN_TEST=0 \
    APP_UNIQUE_ID=0xDA3A6 'APP_TITLE=Fallout 2 CE O3DS TEST' \
    'APP_DESCRIPTION=Experimental Old 3DS build' APP_PRODUCT_CODE=CTR-P-F2O3 \
    "MAKEROM=$(command -v makerom)" "BANNERTOOL=$(command -v bannertool)"
for ext in cia 3dsx elf; do
    test -s "fallout2-ce.$ext"
    cp "fallout2-ce.$ext" "o3ds-dist/fallout2-o3ds-test.$ext"
done
{
    printf 'source_commit=%s\n' "${O3DS_SOURCE_COMMIT:-unknown}"
    printf 'container_image=%s\n' "${O3DS_IMAGE_ID:-native}"
    printf 'cia_unique_id=0xDA3A6\nupdater_disabled=1\n'
    arm-none-eabi-g++ --version
    if command -v dkp-pacman >/dev/null; then dkp-pacman -Q; fi
} > o3ds-dist/BUILD-INFO.txt
cp LICENSE.md o3ds-dist/LICENSE.md
printf 'Modified non-commercial Old 3DS experimental fork. Requires separately obtained game data. Hardware not certified.\n' > o3ds-dist/MODIFICATION-NOTICE.txt
(cd o3ds-dist && sha256sum fallout2-o3ds-test.cia fallout2-o3ds-test.3dsx fallout2-o3ds-test.elf BUILD-INFO.txt LICENSE.md MODIFICATION-NOTICE.txt > SHA256SUMS)
