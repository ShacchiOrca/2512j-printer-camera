# Printer & Game Boy Camera Studio — `2512J` / `AX3295B` (`25Q32` 4 MiB) Public Web SDK

An open-source custom OR1K firmware builder, retro 4-shade camera simulator, SD/USB thermal printer studio, and receipt/ticket generator for `2512J` (`AX3295B`) thermal printer toy cameras.

> **Copyright Notice:** No OEM firmware dumps or copyrighted Game Boy Camera ROM borders/stamps are included in this public release. You supply your own legally dumped camera `.Bin` file and any custom borders or stamps you want to use.

---

## Supported Hardware
- **SoC:** `2512J` (`AX3295B` / OpenRISC OR1K-ND, `kdc-030D` 24-pin camera module)
- **SPI Flash:** `25VQ32DTJG` / `25Q32` (4 MiB NOR Flash)
- **Thermal Printer:** `SA8833CK` stepper driver + `Q4435A` (`MTP02DXD` 384-dot thermal print head)
- **Charger:** `LP4056H`

---

## 1. Requirements & Setup
- **Python 3.9+** (uses Python's standard library only — **zero `pip install` needed!**)
- A Windows, macOS, or Linux PC with any modern web browser.

### Step 1: Dump Your Stock Firmware (Backup First!)
Before modifying your camera, always make a full backup of your original 4 MiB SPI flash chip (`25Q32` / `25VQ32DTJG`):
1. Use a **CH341A** (3.3 V modded) or similar SPI flash programmer with **NeoProgrammer**, **AsProgrammer**, or **flashrom**.
2. Read the full 4 MiB flash and save it as `printercam.Bin`.
3. **Keep a safe backup copy** of `printercam.Bin` in case you ever want to restore stock firmware.
4. Copy `printercam.Bin` into this SDK folder (next to `Launch_Printer_GBC_Studio.bat`).

### Step 2 (Optional): Add Your Own Custom Borders & Stamps
This public package ships without copyrighted ROM art. To add your own custom borders or stamps:
- **Web Studio GBC Simulator PNGs:**
  - Borders (`160×144` PNG): drop into `printer_sdk/gbc_assets/borders/`
  - Stamps (PNG sprite sheets): drop into `printer_sdk/gbc_assets/stamps/`
- **On-Camera Border Overlays (640×360 baseline 4:2:0 JPEGs):**
  - Drop `res_01.jpg` through `res_17.jpg` (plus optional bonus slots `res_20.jpg`, `res_25.jpg`, `res_38.jpg`, `res_39.jpg`) into `printer_sdk/gb_ui_assets/borders/`.
  - **Transparency rule:** Our patched chroma-key blitter treats luma **`Y <= 6` (`#000000`)** as transparent and **`Y >= 16` (`#101010`)** as opaque jet black. Keep the inner photo window pure `#000000` and the outer frame at `#101010` or brighter.

### Step 3: Launch the Web Studio
- **Windows:** Double-click `Launch_Printer_GBC_Studio.bat`
- **macOS / Linux / Terminal:**
  ```bash
  python3 printer_sdk/web_printer.py
  ```
- Open **http://127.0.0.1:8766** in your browser.

---

## 2. Building & Flashing Custom Firmware
1. In **Tab 1 (Firmware & Filters)**, select your `printercam.Bin` in the top bar.
2. Pick up to **22 filters** (or **32** with Game SDRAM reclaimed). Default selection includes:
   - **Game Boy Pocket** *(default on boot)*, **Game Boy Camera**, **Game Boy Color** (4×4 color Bayer), **PlayStation 1** (15-bit stepped dither + scanlines), **1984 Mac 1-Bit**
   - **Liminal Space**, **Vaporwave**, **Synthwave 84**, **Cyberpunk 2077**
   - **Kodak Portra 400**, **Kodak Gold 200**, **Fujifilm Superia 400**, **Early 2000s CCD**, **VHS / Hi8**, **CineStill 800T**, **Kodak Tri-X 400**
3. Choose your tweaks (Game Boy DMG UI theme, mute boot/shutter audio, retro date stamp font, etc.) and click **Build Firmware**.
   - Every filter is automatically verified on the built-in OR1K CPU simulator before output files are written.
4. **Flash to Camera:**
   - **Easy MicroSD Method (Recommended):** Copy `printer_out/DestBin.bin` to the **root** of a FAT32 MicroSD card, insert it into the camera, and power on. Wait for the progress bar to hit 100% — the camera automatically deletes `DestBin.bin` when finished.
   - **SPI Programmer Method:** Flash `printer_out/printer_custom.Bin` directly to the `25Q32` chip.

---

## 3. On-Camera Controls Cheat Sheet
- **Short-Press UP / DOWN** *(Photo Mode, Video Mode, or USB Webcam Mode)*:
  - Cycle through all installed custom filters live on screen, in recordings, and on your PC webcam feed.
- **Hold PRINTER Button** *(Camera Mode or SD Print Mode)*:
  - Opens the dedicated **Print Menu**:
    - `GBC Border` (`Off`, `GBC #01`–`#21`) — live preview right on top of any active filter!
    - `Print Style` (`GBC 1-Bit` default, `GBC 4-Shade`, `1:1 Screen`, `1-Bit Crisp`, `Stock Dither`)
    - `Pixel Size` (`3x True GBC` default, `2x Retro`, `4x Chunky`, `1x Fine`)
    - `Print Ratio` (`GBC 10:9` default, `1:1 Square`, `Auto Fit`, `4:3 Photo`, `Full 16:9` — margin-free cropping!)
    - `Print Tone` (`Normal`, `Lighter`, `Darker`, `High Contrast`)
    - `Print Mode` (`Grayscale` / `Dot Matrix`) & `Print Density`
  - Press **BACK** to close the Print Menu and return straight to Camera / SD Print mode.
- **Plug in USB Cable:**
  - Opens the **USB Mode** selector (also accessible via **Setup → USB Mode** or pressing **MENU** while plugged in):
    - **`USB Print`** — mounts as USB Mass Storage with instant `USBPRINT.JPG` auto-print on eject from the Web Studio.
    - **`Data Transfer`** — standard SD card reader mode.
    - **`Webcam Mode`** — UVC PC Camera mode (works even with an SD card inserted!) with live **UP / DOWN** filter switching.
- **Defaults:** Native 1MP sensor locked (fake 20MP removed), Date Stamp OFF, Sound OFF, Game Boy Pocket filter active on boot, printing while plugged into USB unlocked.

---

## 4. Web Studio Tabs
1. **Firmware & Filters:** Inspect `.Bin` dumps, customize filters, build `DestBin.bin` & `printer_custom.Bin`.
2. **Game Boy Camera Studio:** Browser-based 128×112 4-shade simulator with custom borders & stamps.
3. **SD Card Thermal Printer:** Convert any image into 384-dot thermal prints (supports 90° dynamic-length receipts, `PHOxxxxx.JPG` SD export, and **Print Directly Over USB!**).
4. **Ticket / Violation Generator:** Design and print custom novelty citations and thermal receipts via SD or USB.

---

## Disclaimer
Flashing custom firmware carries inherent risk. Always back up your original SPI flash chip before flashing, and ensure your camera PCB matches the `2512J` (`AX3295B`) + `25Q32` (4 MiB) hardware specification.
