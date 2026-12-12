"""
4 MiB (25VQ32DTJG) Firmware Inspector, Resource Manager, Strip Tweaks, and
SD-Card Thermal Print Preparation for the 2512J / AX3295B Thermal Printer Camera.
"""
import hashlib
import os
import re
import struct
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from sdk.firmware import make_silent_wav_16k, strip_languages_to_english

FLASH_SIZE = 4 * 1024 * 1024   # 4 MiB (25VQ32DTJG / 25Q32)
SECTOR_SIZE = 512
BASE_SDRAM = 0x02000000
FLASH_SDRAM_BASE = 0x002400

# Verified resource roles in printercam.Bin (79 entries @ 0x080600)
OVERLAY_INDICES = list(range(1, 18))       # res_01..res_17: 17x 640x360 photo overlays/frames
GAME_RESOURCE_INDICES = list(range(20, 36))# res_20..res_35: stock game sprites/SFX (~140 KB)
MUSIC_RESOURCE_INDICES = list(range(36, 45))# res_36..res_44: music player BMPs (~405 KB)
AUDIO_BOOT_SHUTDOWN_INDICES = [49, 50]     # res_49 boot chime, res_50 shutdown chime (~110 KB)
AUDIO_MUTE_INDICES = [49, 50, 51]          # res_49 boot, res_50 shutdown, res_51 shutter (~121 KB)
LANG_RESOURCE_INDEX = 72                   # res_72: MX 15-language string table (74 KB)
BOOT_LOGO_INDICES = [70, 69]               # res_70 boot (320x240), res_69 shutdown (320x240)
VERSION_STR_FLASH = (0x0206A3E0 - BASE_SDRAM) + FLASH_SDRAM_BASE  # "20250704V3.6"

# Custom metadata stored in unused last 512 bytes of 4 MiB flash (0x3FFE00..0x3FFFFF)
# NEVER touch 0x07F200..0x0805FF — that holds the CMOS sensor I2C init tables!
PCFW_META_FLASH = 0x3FFE00
PCFW_META_SIZE = 384

RESOURCE_ROLES = {
    70: ("Boot Logo (Power-On)", "boot", 320, 240),
    69: ("Shutdown Logo (Power-Off)", "boot", 320, 240),
    73: ("Main Menu Background", "screen", 320, 240),
    76: ("Settings Menu Background", "screen", 320, 240),
    77: ("UI Screen (res_77)", "screen", 320, 240),
    78: ("UI Screen (res_78)", "screen", 320, 240),
}
for _i in OVERLAY_INDICES:
    RESOURCE_ROLES[_i] = (f"Photo Frame / Border #{_i:02d} (res_{_i:02d})", "overlay", 640, 360)


def _jpeg_dims(blob: bytes):
    i, n = 2, len(blob)
    while i < n - 9:
        if blob[i] != 0xFF:
            i += 1
            continue
        m = blob[i + 1]
        if m in (0xC0, 0xC1, 0xC2):
            h, w = struct.unpack_from(">HH", blob, i + 5)
            return w, h
        if m in (0xD9, 0xDA):
            break
        l = struct.unpack_from(">H", blob, i + 2)[0]
        i += 2 + l
    return 0, 0


def read_pcfw_metadata(raw: bytes):
    hdr = raw[PCFW_META_FLASH : PCFW_META_FLASH + PCFW_META_SIZE]
    if hdr[:4] != b"PCFW":
        return None
    count, flags, uv_swap, osd_on = hdr[4], hdr[5], bool(hdr[6]), bool(hdr[7])
    ids = hdr[8:].split(b"\x00")[0].decode("ascii", errors="replace")
    return {
        "magic": "PCFW",
        "filter_count": count,
        "flags": flags,
        "uv_swap": uv_swap,
        "osd_banner": osd_on,
        "filters": [x for x in ids.split(",") if x],
    }


def inspect_printer_firmware(bin_path: str) -> dict:
    raw = open(bin_path, "rb").read()
    if len(raw) < 0x100000 or raw[4:8] != b"BLDR":
        raise ValueError(f"{bin_path} is not a valid 2512J / AX3295B BLDR firmware image.")

    res_start_sec = struct.unpack_from("<I", raw, 0x18)[0]
    res_sec_count = struct.unpack_from("<I", raw, 0x1C)[0]
    load_addr = struct.unpack_from("<I", raw, 0x20)[0]
    res_base = res_start_sec * SECTOR_SIZE
    first_off = struct.unpack_from("<I", raw, res_base)[0]
    res_count = first_off // 8

    bad_jpegs = []
    ff_corrupt = []
    for i in range(res_count):
        rel, sz = struct.unpack_from("<II", raw, res_base + i * 8)
        blob = raw[res_base + rel : res_base + rel + sz]
        if blob.startswith(b"\xff\xd8\xff"):
            if not blob.endswith(b"\xff\xd9"):
                bad_jpegs.append(i)
            elif blob.count(b"\xff\xff\xff\xff") > 100:
                ff_corrupt.append(i)

    ver = raw[VERSION_STR_FLASH : VERSION_STR_FLASH + 16].split(b"\x00")[0].decode("ascii", errors="replace")
    return {
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "soc_id": "2512J (Ax3295B / OR1K ND)",
        "flash_chip": "25VQ32DTJG (4 MiB)",
        "printer_hw": "SA8833CK Stepper + Q4435A Thermal Head (384 dots)",
        "version": ver,
        "load_addr": f"0x{load_addr:08X}",
        "res_base": f"0x{res_base:06X}",
        "res_count": res_count,
        "res_used_bytes": res_sec_count * SECTOR_SIZE,
        "flash_free_bytes": len(raw) - (res_base + res_sec_count * SECTOR_SIZE),
        "bad_jpegs": bad_jpegs,
        "ff_corrupt": ff_corrupt,
        "cfw": read_pcfw_metadata(raw),
    }


def list_printer_jpeg_resources(bin_path: str) -> list:
    raw = open(bin_path, "rb").read()
    res_start_sec = struct.unpack_from("<I", raw, 0x18)[0]
    res_base = res_start_sec * SECTOR_SIZE
    num_entries = struct.unpack_from("<I", raw, res_base)[0] // 8
    out = []
    for i in range(num_entries):
        if i not in RESOURCE_ROLES:
            continue
        rel, sz = struct.unpack_from("<II", raw, res_base + i * 8)
        blob = raw[res_base + rel : res_base + rel + sz]
        if blob.startswith(b"\xff\xd8\xff"):
            w, h = _jpeg_dims(blob)
            role, cat, rw, rh = RESOURCE_ROLES[i]
            out.append({
                "index": i,
                "name": role,
                "category": cat,
                "width": w,
                "height": h,
                "req_width": rw,
                "req_height": rh,
                "size": sz,
            })
    return out


def extract_printer_resource(bin_path: str, index: int) -> bytes:
    raw = open(bin_path, "rb").read()
    res_start_sec = struct.unpack_from("<I", raw, 0x18)[0]
    res_base = res_start_sec * SECTOR_SIZE
    num_entries = struct.unpack_from("<I", raw, res_base)[0] // 8
    if not (0 <= index < num_entries):
        raise IndexError(f"Resource {index} out of range")
    rel, sz = struct.unpack_from("<II", raw, res_base + index * 8)
    return raw[res_base + rel : res_base + rel + sz]


def make_tiny_bmp_stub() -> bytes:
    """Valid 58-byte 1x1 24-bit black BMP stub for stripping giant music player BMPs."""
    return (
        b"BM" + struct.pack("<IHHI", 58, 0, 0, 54)
        + struct.pack("<IIIHHIIIIII", 40, 1, 1, 1, 24, 0, 4, 0, 0, 0, 0)
        + b"\x00\x00\x00\x00"
    )


def apply_printer_resource_overrides(raw: bytearray, overrides: dict) -> bytearray:
    if not overrides:
        return raw
    res_start_sec = struct.unpack_from("<I", raw, 0x18)[0]
    res_base = res_start_sec * SECTOR_SIZE
    num_entries = struct.unpack_from("<I", raw, res_base)[0] // 8

    # Fast, ultra-safe IN-PLACE mode when every override fits within its original slot:
    # Keeps BLDR sector 0 (0x000000..0x0001FF), res_sec_count (0x1C), all other resource
    # offsets, and NVRAM @ 0x202000 100% untouched!
    can_inplace = True
    for idx, blob in overrides.items():
        if not (0 <= idx < num_entries):
            raise IndexError(f"Resource {idx} out of range")
        _, orig_sz = struct.unpack_from("<II", raw, res_base + idx * 8)
        if len(blob) > orig_sz:
            can_inplace = False
            break

    if can_inplace:
        for idx, blob in overrides.items():
            rel, orig_sz = struct.unpack_from("<II", raw, res_base + idx * 8)
            foff = res_base + rel
            raw[foff : foff + len(blob)] = blob
            if len(blob) < orig_sz:
                raw[foff + len(blob) : foff + orig_sz] = b"\xff" * (orig_sz - len(blob))
            struct.pack_into("<I", raw, res_base + idx * 8 + 4, len(blob))
        return raw

    blobs = []
    for i in range(num_entries):
        if i in overrides:
            blobs.append(overrides[i])
        else:
            rel, sz = struct.unpack_from("<II", raw, res_base + i * 8)
            blobs.append(bytes(raw[res_base + rel : res_base + rel + sz]))

    table = bytearray()
    payload = bytearray()
    cur_off = num_entries * 8
    for b in blobs:
        table += struct.pack("<II", cur_off, len(b))
        payload += b
        cur_off += len(b)

    res_total = len(table) + len(payload)
    if res_base + res_total > 0x202000:
        raise ValueError(f"Resource pack ({res_total} B) would overlap NVRAM @ 0x202000! Use smaller/lower-quality JPEGs.")

    res_sec_count = (res_total + SECTOR_SIZE - 1) // SECTOR_SIZE
    struct.pack_into("<I", raw, 0x1C, res_sec_count)
    raw[res_base : res_base + res_total] = table + payload
    raw[res_base + res_total : 0x202000] = b"\xff" * (0x202000 - (res_base + res_total))
    return raw
