#!/usr/bin/env bash
# Build the tag radio firmware: clone MeshCore at the tested commit, apply the
# patch, build with PlatformIO. Needs git and PlatformIO (pio) installed.
#
#   ./firmware/build.sh                 # builds every supported board
#   ./firmware/build.sh Heltec_v2_tag_radio_ble
#
# Output: build/<env>/{bootloader,partitions,firmware}.bin
set -euo pipefail

MESHCORE_REPO="https://github.com/meshcore-dev/MeshCore.git"
MESHCORE_COMMIT="75b04ef06def54b348400cb1b138afb6749ffd4f"
ENVS=("$@")
[ ${#ENVS[@]} -eq 0 ] && ENVS=(Heltec_v2_tag_radio_ble Heltec_Wireless_Tracker_tag_radio_ble)

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
WORK="$ROOT/build/MeshCore"

if [ ! -d "$WORK/.git" ]; then
  git clone "$MESHCORE_REPO" "$WORK"
fi
cd "$WORK"
git fetch --quiet origin
git checkout --quiet --force "$MESHCORE_COMMIT"
git clean -fdq examples variants
git apply "$HERE/meshcore-tag-radio.patch"

for env in "${ENVS[@]}"; do
  pio run -e "$env"
  mkdir -p "$ROOT/build/$env"
  for f in bootloader partitions firmware; do
    cp ".pio/build/$env/$f.bin" "$ROOT/build/$env/"
  done
  echo "Built $env -> build/$env/"
done
