#!/usr/bin/env bash
# Build an exact committed revision, not the working tree. No game data/SD writes.
set -euo pipefail
root="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
cd "$root"
mode="${1:---docker}"
[[ "$mode" == --docker || "$mode" == --native ]] || { echo "Usage: $0 [--docker|--native] [commit/ref]" >&2; exit 2; }
ref="${2:-HEAD}"
sha="$(git rev-parse --verify "$ref^{commit}")"
if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
    echo "Note: uncommitted changes are not included." >&2
fi
destination="$root/o3ds-artifacts/$sha"
[[ ! -e "$destination" ]] || { echo "Build destination already exists: $destination" >&2; exit 2; }
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
git archive "$sha" | tar -xf - -C "$work"
test -f "$work/tools/o3ds/build-native.sh"
if [[ "$mode" == --docker ]]; then
    command -v docker >/dev/null || { echo "Install Docker or use --native with devkitPro" >&2; exit 2; }
    image="fallout2-o3ds-devkit:${sha:0:12}"
    docker build --build-arg "BASE_IMAGE=${O3DS_BASE_IMAGE:-devkitpro/devkitarm:latest}" -t "$image" "$work/tools/o3ds"
    image_id="$(docker image inspect --format '{{.Id}}' "$image")"
    docker run --rm --user "$(id -u):$(id -g)" -v "$work:/src" -w /src \
        -e O3DS_ISOLATED_BUILD=1 -e "O3DS_SOURCE_COMMIT=$sha" -e "O3DS_IMAGE_ID=$image_id" \
        -e "O3DS_JOBS=${O3DS_JOBS:-2}" "$image" bash tools/o3ds/build-native.sh
else
    (cd "$work" && O3DS_ISOLATED_BUILD=1 O3DS_SOURCE_COMMIT="$sha" bash tools/o3ds/build-native.sh)
fi
(cd "$work/o3ds-dist" && sha256sum -c SHA256SUMS)
mkdir -p "$(dirname "$destination")"
mkdir "$destination"
cp "$work/o3ds-dist/"* "$destination/"
echo "Verified build: $destination"
