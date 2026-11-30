#!/usr/bin/env bash
# Build the tag radio firmware: clone MeshCore at the tested commit, apply the
# patch, build with PlatformIO. Needs git, python3 and PlatformIO (pio) installed.
#
#   ./firmware/build.sh                 # builds every supported board
#   ./firmware/build.sh Heltec_v3_tag_radio_ble
#
# Output, per board:
#   build/<env>/       PlatformIO's own files (bootloader.bin, partitions.bin, firmware.bin / firmware.uf2 ...)
#   build/release/     ready-to-flash single files, the same ones attached to each GitHub release:
#     discgolf-tags-<board>-merged.bin   ESP32 full install, flash at 0x0 (MeshCore web flasher "Custom firmware")
#     discgolf-tags-<board>.bin          ESP32 update, flash at 0x10000, keeps identity and contacts
#     discgolf-tags-<board>.uf2          nRF52 / Pico: copy onto the radio's USB drive
#     discgolf-tags-<board>-dfu.zip      nRF52: DFU package for web flashers that use serial DFU
set -euo pipefail

MESHCORE_REPO="https://github.com/meshcore-dev/MeshCore.git"
MESHCORE_COMMIT="75b04ef06def54b348400cb1b138afb6749ffd4f"

# PlatformIO env -> short board name used in the release file names
declare -A BOARD=(
  [Heltec_v2_tag_radio_ble]=heltec-v2
  [Heltec_v3_tag_radio_ble]=heltec-v3
  [heltec_v4_tag_radio_ble]=heltec-v4
  [Heltec_Wireless_Tracker_tag_radio_ble]=heltec-tracker-v1.1
  [heltec_tracker_v2_tag_radio_ble]=heltec-tracker-v2
  [RAK_4631_tag_radio_ble]=rak4631
  [LilyGo_T-Echo_tag_radio_ble]=t-echo
  [PicoW_Waveshare_tag_radio]=pico-w-waveshare
)
ENVS=("$@")
[ ${#ENVS[@]} -eq 0 ] && ENVS=(Heltec_v2_tag_radio_ble Heltec_v3_tag_radio_ble heltec_v4_tag_radio_ble \
                               Heltec_Wireless_Tracker_tag_radio_ble \
                               RAK_4631_tag_radio_ble LilyGo_T-Echo_tag_radio_ble PicoW_Waveshare_tag_radio)

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
WORK="$ROOT/build/MeshCore"
REL="$ROOT/build/release"
mkdir -p "$REL"

if [ ! -d "$WORK/.git" ]; then
  git clone "$MESHCORE_REPO" "$WORK"
fi
cd "$WORK"
git fetch --quiet origin
git checkout --quiet --force "$MESHCORE_COMMIT"
git clean -fdq examples variants
git apply "$HERE/meshcore-tag-radio.patch"

for env in "${ENVS[@]}"; do
  name="${BOARD[$env]:?no board name for $env in build.sh}"
  pio run -e "$env"
  # nRF52 builds only make a .hex; MeshCore's create_uf2 target converts it for drag-and-drop
  if [ -f ".pio/build/$env/firmware.hex" ] && [ ! -f ".pio/build/$env/firmware.uf2" ]; then
    pio run -e "$env" -t create_uf2
  fi
  out="$ROOT/build/$env"
  mkdir -p "$out"
  for f in bootloader.bin partitions.bin firmware.bin firmware.uf2 firmware.zip firmware.hex; do
    [ -f ".pio/build/$env/$f" ] && cp ".pio/build/$env/$f" "$out/"
  done
  if [ -f "$out/bootloader.bin" ]; then
    python3 "$HERE/merge_bin.py" "$out" "$HERE/boot_app0.bin" "$REL/discgolf-tags-$name-merged.bin"
    cp "$out/firmware.bin" "$REL/discgolf-tags-$name.bin"
  fi
  [ -f "$out/firmware.uf2" ] && cp "$out/firmware.uf2" "$REL/discgolf-tags-$name.uf2"
  [ -f "$out/firmware.zip" ] && cp "$out/firmware.zip" "$REL/discgolf-tags-$name-dfu.zip"
  echo "Built $env -> build/$env/ and build/release/discgolf-tags-$name*"
done
