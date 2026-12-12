#!/usr/bin/env python3
"""
Printer & Game Boy Camera Studio — Local Web Server (Port 8766)
Completely separate from the JT5295 Toy Camera Studio (Port 8765).
"""
import base64
import json
import os
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PKG_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(PKG_DIR)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from sdk.filters import DEFAULT_SELECTION, load_filter_catalog
from web_sdk import render_original_png_bytes, render_single_filter_png_bytes

from printer_sdk.firmware import (
    extract_printer_resource,
    inspect_printer_firmware,
    list_printer_jpeg_resources,
)
from printer_sdk.patcher import (
    MAX_FILTERS_EXPANDED,
    MAX_FILTERS_STANDARD,
    build_printer_firmware,
)

WEB_DIR = os.path.join(PKG_DIR, "web")
OUT_DIR = os.path.join(ROOT_DIR, "printer_out")
CUSTOM_RES_DIR = os.path.join(PKG_DIR, "custom_resources")
GBC_BORDERS_DIR = os.path.join(PKG_DIR, "gbc_assets", "borders")
GBC_STAMPS_DIR = os.path.join(PKG_DIR, "gbc_assets", "stamps")
CUSTOM_JSON = os.path.join(ROOT_DIR, "filters_custom.json")


def list_printer_bins() -> list:
    out = []
    for folder, prefix in [(ROOT_DIR, ""), (OUT_DIR, "printer_out/")]:
        if not os.path.isdir(folder):
            continue
        for fn in sorted(os.listdir(folder)):
            if fn.lower().endswith(".bin"):
                full = os.path.join(folder, fn)
                if os.path.isfile(full) and os.path.getsize(full) == 4 * 1024 * 1024:
                    out.append(prefix + fn)
    # Prefer clean printercam.Bin first
    out.sort(key=lambda x: (0 if x.lower() == "printercam.bin" else 1, x.lower()))
    return out


def resolve_bin(rel: str) -> str:
    full = os.path.abspath(os.path.join(ROOT_DIR, rel))
    if not full.startswith(os.path.abspath(ROOT_DIR)):
        raise ValueError("Invalid path")
    return full


def load_staged_overrides() -> dict:
    overrides = {}
    if not os.path.isdir(CUSTOM_RES_DIR):
        return overrides
    for fn in os.listdir(CUSTOM_RES_DIR):
        if fn.startswith("res_") and fn.endswith(".jpg"):
            try:
                idx = int(fn[4:-4])
                overrides[idx] = open(os.path.join(CUSTOM_RES_DIR, fn), "rb").read()
            except ValueError:
                pass
    return overrides


class PrinterStudioHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj, status=200):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_bytes(self, data: bytes, ctype: str, filename: str = None):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        n = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        try:
            if path in ("/", "/index.html"):
                self._send_bytes(open(os.path.join(WEB_DIR, "index.html"), "rb").read(), "text/html; charset=utf-8")
                return

            if path == "/api/bins":
                self._send_json({"bins": list_printer_bins()})
                return

            if path == "/api/filters":
                catalog = load_filter_catalog(CUSTOM_JSON)
                self._send_json({
                    "filters": list(catalog.values()),
                    "max_standard": MAX_FILTERS_STANDARD,
                    "max_expanded": MAX_FILTERS_EXPANDED,
                    "default_selection": [
                        "gbpocket", "gbcam", "gbcolor", "ps1", "mac1bit",
                        "liminal", "vaporwave", "synthwave", "cyberpunk",
                        "portra400", "gold200", "superia400", "ccd2000", "vhs", "cinestill800t", "trix400",
                    ],
                })
                return

            if path == "/api/thumb":
                fid = qs.get("id", [""])[0]
                if fid == "__orig__":
                    self._send_bytes(render_original_png_bytes(), "image/png")
                    return
                catalog = load_filter_catalog(CUSTOM_JSON)
                if fid not in catalog:
                    self._send_json({"error": "Unknown filter"}, 404)
                    return
                self._send_bytes(render_single_filter_png_bytes(catalog[fid]), "image/png")
                return

            if path == "/api/inspect":
                rel = qs.get("file", [""])[0]
                info = inspect_printer_firmware(resolve_bin(rel))
                info["file"] = rel
                self._send_json(info)
                return

            if path == "/api/resources":
                rel = qs.get("file", [""])[0]
                items = list_printer_jpeg_resources(resolve_bin(rel))
                ov = load_staged_overrides()
                for it in items:
                    it["overridden"] = it["index"] in ov
                    if it["overridden"]:
                        it["size"] = len(ov[it["index"]])
                self._send_json({"resources": items, "override_count": len(ov)})
                return

            if path == "/api/resource-img":
                rel = qs.get("file", [""])[0]
                idx = int(qs.get("idx", ["-1"])[0])
                ov_path = os.path.join(CUSTOM_RES_DIR, f"res_{idx:02d}.jpg")
                if os.path.isfile(ov_path):
                    blob = open(ov_path, "rb").read()
                else:
                    blob = extract_printer_resource(resolve_bin(rel), idx)
                self._send_bytes(blob, "image/jpeg")
                return

            if path == "/api/usb-drives":
                import ctypes, string
                drives = []
                if os.name == "nt":
                    bitmask = ctypes.windll.kernel32.GetLogicalDrives()
                    for i, letter in enumerate(string.ascii_uppercase):
                        if not (bitmask & (1 << i)):
                            continue
                        root = f"{letter}:\\"
                        dtype = ctypes.windll.kernel32.GetDriveTypeW(root)
                        if dtype == 2:  # DRIVE_REMOVABLE
                            has_photo = os.path.isdir(os.path.join(root, "PHOTO"))
                            drives.append({"drive": root, "has_photo": has_photo})
                drives.sort(key=lambda d: (not d["has_photo"], d["drive"]))
                self._send_json({"drives": drives})
                return

            if path == "/api/gbc-assets":
                borders = sorted(f for f in os.listdir(GBC_BORDERS_DIR) if f.endswith(".png")) if os.path.isdir(GBC_BORDERS_DIR) else []
                stamps = sorted(f for f in os.listdir(GBC_STAMPS_DIR) if f.endswith(".png") and f.startswith("StampCat")) if os.path.isdir(GBC_STAMPS_DIR) else []
                self._send_json({"borders": borders, "stamps": stamps})
                return

            if path.startswith("/api/gbc-border/"):
                fn = os.path.basename(path[len("/api/gbc-border/"):])
                self._send_bytes(open(os.path.join(GBC_BORDERS_DIR, fn), "rb").read(), "image/png")
                return

            if path.startswith("/api/gbc-stamp/"):
                fn = os.path.basename(path[len("/api/gbc-stamp/"):])
                self._send_bytes(open(os.path.join(GBC_STAMPS_DIR, fn), "rb").read(), "image/png")
                return

            if path.startswith("/api/download/"):
                fn = os.path.basename(path[len("/api/download/"):])
                full = os.path.join(OUT_DIR, fn)
                ctype = "image/png" if fn.lower().endswith(".png") else "application/octet-stream"
                self._send_bytes(open(full, "rb").read(), ctype, filename=fn)
                return

            self._send_json({"error": "Not found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 500)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            if path == "/api/usb-send":
                data = self._read_json()
                drive = data.get("drive", "")
                if not drive or len(drive) < 2 or drive[1] != ":" or not os.path.isdir(drive[:3]):
                    self._send_json({"error": "No USB camera drive found. Plug in camera in Mass Storage mode & click Refresh USB."}, 400)
                    return
                root = drive[:3]
                kind = data.get("kind", "photo")
                if kind == "usb_print":
                    # Direct USB Print: write USBPRINT.JPG to root of camera SD & send Windows USB Eject
                    # so the camera's usb_direct_print_hook immediately prints it out & deletes it!
                    raw = base64.b64decode(data["b64"])
                    if not raw.startswith(b"\xff\xd8\xff"):
                        self._send_json({"error": "Expected valid JPEG"}, 400)
                        return
                    dst = os.path.join(root, "USBPRINT.JPG")
                    with open(dst, "wb") as f:
                        f.write(raw)
                        f.flush()
                        os.fsync(f.fileno())
                    ejected = False
                    if os.name == "nt":
                        try:
                            import ctypes
                            k32 = ctypes.windll.kernel32
                            vol = f"\\\\.\\{root[0]}:"
                            h = k32.CreateFileW(vol, 0xC0000000, 3, None, 3, 0, None)
                            if h not in (-1, 0):
                                ret = ctypes.c_ulong(0)
                                k32.DeviceIoControl(h, 0x00090018, None, 0, None, 0, ctypes.byref(ret), None)  # FSCTL_LOCK_VOLUME
                                k32.DeviceIoControl(h, 0x00090020, None, 0, None, 0, ctypes.byref(ret), None)  # FSCTL_DISMOUNT_VOLUME
                                ejected = bool(k32.DeviceIoControl(h, 0x002D4808, None, 0, None, 0, ctypes.byref(ret), None))  # IOCTL_STORAGE_EJECT_MEDIA
                                k32.CloseHandle(h)
                        except Exception:
                            pass
                    self._send_json({"saved_to": dst, "ejected": ejected, "size": len(raw)})
                    return
                if kind == "destbin":
                    src = os.path.join(OUT_DIR, "DestBin.bin")
                    if not os.path.isfile(src):
                        self._send_json({"error": "Build firmware first!"}, 400)
                        return
                    dst = os.path.join(root, "DestBin.bin")
                    open(dst, "wb").write(open(src, "rb").read())
                    self._send_json({"saved_to": dst, "size": os.path.getsize(dst)})
                    return
                raw = base64.b64decode(data["b64"])
                if not raw.startswith(b"\xff\xd8\xff"):
                    self._send_json({"error": "Expected valid JPEG"}, 400)
                    return
                photo_dir = os.path.join(root, "PHOTO")
                os.makedirs(photo_dir, exist_ok=True)
                fn = os.path.basename(data.get("filename", "")).upper()
                if not (fn.startswith("PHO") and fn.endswith(".JPG") and len(fn) == 12 and fn[3:8].isdigit()):
                    # Auto-pick next available PHO09xxx.JPG
                    existing = set(f.upper() for f in os.listdir(photo_dir))
                    for n in range(9001, 9999):
                        cand = f"PHO{n:05d}.JPG"
                        if cand not in existing:
                            fn = cand
                            break
                dst = os.path.join(photo_dir, fn)
                open(dst, "wb").write(raw)
                self._send_json({"saved_to": dst, "filename": fn, "size": len(raw)})
                return

            if path == "/api/upload-resource":
                data = self._read_json()
                idx = int(data["index"])
                raw = base64.b64decode(data["b64"])
                if not raw.startswith(b"\xff\xd8\xff"):
                    self._send_json({"error": "Expected valid JPEG"}, 400)
                    return
                os.makedirs(CUSTOM_RES_DIR, exist_ok=True)
                open(os.path.join(CUSTOM_RES_DIR, f"res_{idx:02d}.jpg"), "wb").write(raw)
                self._send_json({"saved": idx, "size": len(raw)})
                return

            if path == "/api/reset-resource":
                data = self._read_json()
                idx = int(data["index"])
                p = os.path.join(CUSTOM_RES_DIR, f"res_{idx:02d}.jpg")
                if os.path.isfile(p):
                    os.remove(p)
                self._send_json({"reset": idx})
                return

            if path == "/api/build":
                data = self._read_json()
                full = resolve_bin(data["base"])
                catalog = load_filter_catalog(CUSTOM_JSON)
                selected = [catalog[fid] for fid in data.get("filters", []) if fid in catalog]
                if not selected:
                    self._send_json({"error": "Select at least 1 filter"}, 400)
                    return
                ov = load_staged_overrides()
                res = build_printer_firmware(
                    base_bin=full,
                    selected_filters=selected,
                    out_dir=OUT_DIR,
                    uv_swap=bool(data.get("uv_swap", True)),
                    dither=data.get("dither", "medium"),
                    osd_banner=bool(data.get("osd_banner", True)),
                    date_style=data.get("date_style", "film90s"),
                    gb_ui_theme=bool(data.get("gb_ui_theme", True)),
                    gb_borders_pack=bool(data.get("gb_borders_pack", True)),
                    hide_games_music=bool(data.get("hide_games_music", True)),
                    usb_print_unlock=bool(data.get("usb_print_unlock", True)),
                    gbc_exact_print=bool(data.get("gbc_exact_print", True)),
                    zoom_to_border=bool(data.get("zoom_to_border", True)),
                    mute_boot_music=bool(data.get("mute_boot_music", True)),
                    auto_delete_destbin=bool(data.get("auto_delete_destbin", True)),
                    strip_games=bool(data.get("strip_games", False)),
                    strip_music=bool(data.get("strip_music", False)),
                    strip_languages=bool(data.get("strip_languages", False)),
                    mute_audio=bool(data.get("mute_audio", False)),
                    resource_overrides=ov if ov else None,
                    render_preview=True,
                )
                self._send_json({
                    "engine_addr": res["engine_addr"],
                    "engine_bytes": res["engine_bytes"],
                    "engine_cap": res["engine_cap"],
                    "engine_free": res["engine_free"],
                    "date_style": res["date_style"],
                    "dither": res["dither"],
                    "osd_banner": res["osd_banner"],
                    "strip_games": res["strip_games"],
                    "strip_music": res["strip_music"],
                    "strip_languages": res["strip_languages"],
                    "mute_audio": res["mute_audio"],
                    "flash_saved_bytes": res["flash_saved_bytes"],
                    "custom_resources": len(ov),
                    "sim_stats": [{"slot": s[0], "id": s[1], "name": s[2], "est_ms": round(s[4], 1)} for s in res["sim_stats"]],
                    "downloads": {
                        "sd_bin": "/api/download/DestBin.bin",
                        "spi_bin": "/api/download/printer_custom.Bin",
                        "preview_png": "/api/download/printer_preview.png",
                    },
                    "bins": list_printer_bins(),
                })
                return

            self._send_json({"error": "Not found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 500)


def main():
    port = int(os.environ.get("PORT", "8766"))
    server = ThreadingHTTPServer(("127.0.0.1", port), PrinterStudioHandler)
    url = f"http://127.0.0.1:{port}"
    print(f"Printer & Game Boy Camera Studio running at {url}")
    if not os.environ.get("NO_BROWSER"):
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
