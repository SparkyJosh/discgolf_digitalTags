#!/usr/bin/env python3
"""Combine an ESP32 build into one file that flashes at address 0x0.

    merge_bin.py <build dir> <boot_app0.bin> <output.bin>

<build dir> holds PlatformIO's bootloader.bin, partitions.bin and firmware.bin.
The bootloader address comes from the chip type in the bootloader header
(0x1000 on the original ESP32, 0x0 on the S3/C3/C6), and the otadata and app
addresses are read from the partition table, so nothing is hard-coded per board.
Gaps are filled with 0xFF, the erased-flash value. Only the Python standard library.
"""
import struct
import sys
from pathlib import Path

CHIP_NAMES = {0: "ESP32", 2: "ESP32-S2", 5: "ESP32-C3", 9: "ESP32-S3", 12: "ESP32-C2", 13: "ESP32-C6"}
PARTITION_TABLE = 0x8000


def chip_of(bootloader: bytes) -> int:
    if bootloader[0] != 0xE9:
        sys.exit("bootloader.bin does not start with an ESP image header")
    return struct.unpack_from("<H", bootloader, 12)[0]


def partitions(table: bytes):
    """Yield (type, subtype, offset, size) for each entry."""
    for i in range(0, len(table) - 31, 32):
        magic, ptype, subtype, offset, size = struct.unpack_from("<HBBII", table, i)
        if magic != 0x50AA:          # 0xAA 0x50 on disk; anything else ends the table
            break
        yield ptype, subtype, offset, size


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    build, boot_app0, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    bootloader = (build / "bootloader.bin").read_bytes()
    table = (build / "partitions.bin").read_bytes()
    app = (build / "firmware.bin").read_bytes()

    chip = chip_of(bootloader)
    boot_at = 0x1000 if chip == 0 else 0x0
    entries = list(partitions(table))
    otadata = next((o for t, s, o, _ in entries if t == 1 and s == 0), None)
    apps = [(s, o) for t, s, o, _ in entries if t == 0]
    if not apps:
        sys.exit("no app partition in partitions.bin")
    # factory (0x00) if present, else ota_0 (0x10): where the bootloader starts
    app_at = next((o for s, o in apps if s == 0x00), None) or next(o for s, o in apps if s == 0x10)

    parts = [(boot_at, bootloader), (PARTITION_TABLE, table), (app_at, app)]
    if otadata is not None:
        parts.append((otadata, Path(boot_app0).read_bytes()))
    parts.sort()
    image = bytearray()
    for addr, data in parts:
        if addr < len(image):
            sys.exit(f"overlap at 0x{addr:x}")
        image += b"\xff" * (addr - len(image)) + data
    out.write_bytes(image)
    where = ", ".join(f"0x{a:x}" for a, _ in parts)
    print(f"{out.name}: {CHIP_NAMES.get(chip, chip)}, parts at {where}, {len(image)} bytes")


if __name__ == "__main__":
    main()
