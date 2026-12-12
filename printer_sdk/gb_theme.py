"""
Authentic Game Boy DMG 4-Shade Olive-Green UI Theme Generator for the 2512J Printer Camera.
Replaces stock childish clip-art (res_38..44 BMPs, res_69/70 boot/shutdown, res_73/76/77/78 UI)
with crisp 4-shade DMG pixel art (#9bbc0f, #8bac0f, #306230, #0f380f).
"""
import os
import struct
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from sdk.patcher import FONT_5X7

# Authentic 1989/1998 Game Boy DMG 4-shade olive palette (R, G, B)
DMG_LIGHT = (155, 188, 15)   # #9bbc0f (LCD background)
DMG_MID1  = (139, 172, 15)   # #8bac0f (subtle LCD grid / shadow)
DMG_MID2  = (48, 98, 48)     # #306230 (midtone fill)
DMG_DARK  = (15, 56, 15)     # #0f380f (crisp pixel ink)

ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gb_ui_assets")


class CanvasRGB:
    def __init__(self, w: int, h: int, fill=DMG_LIGHT):
        self.w = w
        self.h = h
        self.buf = bytearray(w * h * 3)
        r, g, b = fill
        row = bytes([r, g, b]) * w
        for y in range(h):
            self.buf[y * w * 3 : (y + 1) * w * 3] = row

    def px(self, x: int, y: int, c):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.buf[i], self.buf[i + 1], self.buf[i + 2] = c

    def rect(self, x0: int, y0: int, w: int, h: int, c):
        for y in range(max(0, y0), min(self.h, y0 + h)):
            for x in range(max(0, x0), min(self.w, x0 + w)):
                i = (y * self.w + x) * 3
                self.buf[i], self.buf[i + 1], self.buf[i + 2] = c

    def frame(self, x0: int, y0: int, w: int, h: int, thick: int, c):
        self.rect(x0, y0, w, thick, c)
        self.rect(x0, y0 + h - thick, w, thick, c)
        self.rect(x0, y0, thick, h, c)
        self.rect(x0 + w - thick, y0, thick, h, c)

    def draw_text(self, text: str, cx: int, y0: int, scale: int = 2, fg=DMG_DARK, center: bool = True):
        s = text.upper()
        tw = len(s) * 6 * scale - scale
        x = cx - tw // 2 if center else cx
        for ch in s:
            cols = FONT_5X7.get(ch, FONT_5X7[" "])
            for col_i, col_bits in enumerate(cols):
                for row_i in range(7):
                    if (col_bits >> row_i) & 1:
                        self.rect(x + col_i * scale, y0 + row_i * scale, scale, scale, fg)
            x += 6 * scale

    def draw_sprite(self, rows: list, x0: int, y0: int, scale: int, pal: dict):
        for ry, row in enumerate(rows):
            for rx, ch in enumerate(row):
                if ch in pal:
                    self.rect(x0 + rx * scale, y0 + ry * scale, scale, scale, pal[ch])

    def to_bmp24(self) -> bytes:
        """Encodes as standard 54-byte bottom-up 24-bit BGR BMP (exact match for printercam.Bin)."""
        row_bytes = (self.w * 3 + 3) & ~3
        pad = row_bytes - self.w * 3
        pix = bytearray()
        for y in range(self.h - 1, -1, -1):
            base = y * self.w * 3
            for x in range(self.w):
                r, g, b = self.buf[base + x * 3 : base + x * 3 + 3]
                pix.extend((b, g, r))
            if pad:
                pix.extend(b"\x00" * pad)
        hdr = (
            b"BM"
            + struct.pack("<IHHI", 54 + len(pix), 0, 0, 54)
            + struct.pack("<IIIHHIIIIII", 40, self.w, self.h, 1, 24, 0, len(pix), 0, 0, 0, 0)
        )
        return hdr + bytes(pix)


# 16x14 crisp Game Boy DMG pixel-art icons
ICON_SHOOT = [
    "....DDDDDDDD....",
    "...DMMMMMMMMD...",
    "..DMMMMMMMMMMD..",
    ".DDDDDDDDDDDDDD.",
    ".DMMLLLLLLLLMMD.",
    ".DMLDDDDDDDDLMD.",
    ".DMLDMMLLMMDLMd.".replace("d", "D"),
    ".DMLDMLDDLMMLMD.",
    ".DMLDMLDDLMMLMD.",
    ".DMLDMMLLMMDLMD.",
    ".DMLDDDDDDDDLMD.",
    ".DMMLLLLLLLLMMD.",
    ".DDDDDDDDDDDDDD.",
    "................",
]

ICON_VIDEO = [
    "................",
    "..DDDD....DDDD..",
    ".DMMLLD..DMMLLD.",
    ".DMLDMD..DMLDMD.",
    ".DMMMMD..DMMMMD.",
    "..DDDDDDDDDDDD..",
    ".DMMMMMMMMMMMD..",
    ".DMLDDDDDDLMDD.D",
    ".DMLDLLLLDLMDDDD",
    ".DMLDLLLLDLMDDMD",
    ".DMLDDDDDDLMDDDD",
    ".DMMMMMMMMMMMD.D",
    "..DDDDDDDDDDDD..",
    "................",
]

ICON_PRINT = [
    "...DDDDDDDDDD...",
    "...DLLLLLLLLD...",
    "...DLDDDDDDLD...",
    "...DLLLLLLLLD...",
    ".DDDDDDDDDDDDDD.",
    "DMMMMMMMMMMMMMMD",
    "DMDDDDDDDDDDDDMD",
    "DMMLLLLLLLLLLMMD",
    "DMMMMMMMMMMMMMMD",
    ".DDDDDDDDDDDDDD.",
    "...DLLLLLLLLD...",
    "...DLDDLLDDLD...",
    "...DLLLLLLLLD...",
    "...D.D.DD.D.D...",
]

ICON_SETUP = [
    "......DDDD......",
    "......DMMD......",
    "..DD..DMMD..DD..",
    ".DMMD.DMMD.DMMD.",
    "..DMMDDDDDDMMD..",
    "...DMMLLLLMMD...",
    "DDDDMLDDDDLMDDDD",
    "DMMMLDMMMMDLMMMD",
    "DDDDMLDDDDLMDDDD",
    "...DMMLLLLMMD...",
    "..DMMDDDDDDMMD..",
    ".DMMD.DMMD.DMMD.",
    "..DD..DMMD..DD..",
    "......DDDD......",
]

ORCA_DMG = [
    "..............DD........",
    ".............DMMD.......",
    "............DMMMD.......",
    "............DMMMD.......",
    "...........DMMMMD.......",
    "..........DMMMLMD.......",
    ".......DDDDMMLLMMMDD....",
    ".....DDMMMMMLLLMMMMMMD..",
    "....DMMLLMMMMMMMMMMLMMD.",
    "...DMMMLLMMMMMMMMMMMMMDD",
    "..DMMMDMMMMMMMMMMMMMMD..",
    "..DMMMMMMMMMMMMMMMDDD...",
    "..DDMMMMMMMMMMMMDD..DD..",
    "...DDLLLLLLMMMMDD..DMMD.",
    "....DDLLLLLLLMMD..DMMMD.",
    ".....DDLLLMMMMMD.DMMMMD.",
    "......DD..DDDLMMDDMMMD..",
    "............DDMMMMDDD...",
]

PAL_DMG = {"D": DMG_DARK, "M": DMG_MID2, "L": DMG_LIGHT, "G": DMG_MID1}


# Exact Main Menu 96x96 icon coordinates read from printercam.Bin @ 0x0206A4C8
MAINMENU_ICON_COORDS = [
    (14, 20),   # slot 0: SHOOT
    (112, 20),  # slot 1: VIDEO
    (210, 20),  # slot 2: PRINT
    (14, 124),  # slot 3: SETUP
]

PAL_DMG_SEL = {"D": DMG_LIGHT, "M": DMG_MID1, "L": DMG_DARK, "G": DMG_MID2}


def _draw_icon_card(c: CanvasRGB, x0: int, y0: int, icon_rows, label: str, selected: bool):
    """Draws a 96x96 Game Boy DMG icon card onto canvas `c` at (x0, y0)."""
    if selected:
        # Highlighted / selected state: bold inverted DMG dark card with corner cursor ticks
        c.rect(x0 + 2, y0 + 2, 92, 92, DMG_DARK)
        c.frame(x0 + 2, y0 + 2, 92, 92, 2, DMG_LIGHT)
        c.frame(x0 + 5, y0 + 5, 86, 86, 2, DMG_MID1)
        # Corner cursor markers
        c.rect(x0 + 6, y0 + 6, 8, 3, DMG_LIGHT)
        c.rect(x0 + 6, y0 + 6, 3, 8, DMG_LIGHT)
        c.rect(x0 + 82, y0 + 6, 8, 3, DMG_LIGHT)
        c.rect(x0 + 87, y0 + 6, 3, 8, DMG_LIGHT)
        if icon_rows:
            c.draw_sprite(icon_rows, x0 + 16, y0 + 11, 4, PAL_DMG_SEL)
        if label:
            c.rect(x0 + 8, y0 + 70, 80, 18, DMG_LIGHT)
            c.draw_text(label, x0 + 48, y0 + 72, scale=2, fg=DMG_DARK, center=True)
    else:
        # Unselected state (baked into res_44.bmp so all 4 icons remain visible!)
        c.rect(x0 + 4, y0 + 4, 88, 88, DMG_LIGHT)
        c.frame(x0 + 4, y0 + 4, 88, 88, 2, DMG_MID2)
        # Subtle drop shadow
        c.rect(x0 + 7, y0 + 92, 86, 2, DMG_MID1)
        c.rect(x0 + 92, y0 + 7, 2, 87, DMG_MID1)
        if icon_rows:
            c.draw_sprite(icon_rows, x0 + 16, y0 + 11, 4, PAL_DMG)
        if label:
            c.rect(x0 + 8, y0 + 70, 80, 18, DMG_MID2)
            c.draw_text(label, x0 + 48, y0 + 72, scale=2, fg=DMG_LIGHT, center=True)


def make_gb_icon_bmp(icon_rows, label: str) -> bytes:
    """Renders the SELECTED 96x96 DMG icon BMP (blitted on top of res_44.bmp by firmware)."""
    c = CanvasRGB(96, 96, DMG_LIGHT)
    _draw_icon_card(c, 0, 0, icon_rows, label, selected=True)
    return c.to_bmp24()


def make_gb_mainmenu_bg_bmp() -> bytes:
    """
    Renders the 320x240 Main Menu background (res_44.bmp) with all 4 UNSELECTED
    Game Boy DMG icons baked at the exact hardware coordinates (0x0206A4C8), plus
    an Orca GB Cam badge in the lower-right where Games & Music used to be.
    """
    c = CanvasRGB(320, 240, DMG_LIGHT)
    for y in range(0, 240, 4):
        for x in range(0, 320, 4):
            c.px(x, y, DMG_MID1)
    # Compact top header bar (y=0..17, clear of y=20 icons!)
    c.rect(0, 0, 320, 17, DMG_DARK)
    c.draw_text("ORCA GAME BOY CAMERA", 160, 2, scale=2, fg=DMG_LIGHT, center=True)
    # Compact bottom status bar (y=223..239, clear of y=124+96=220 icons!)
    c.rect(0, 223, 320, 17, DMG_MID2)
    c.draw_text("ARROWS:MOVE   OK:OPEN", 160, 225, scale=2, fg=DMG_LIGHT, center=True)

    # Bake all 4 unselected icons at exact 0x0206A4C8 positions
    items = [
        (ICON_SHOOT, "SHOOT"),
        (ICON_VIDEO, "VIDEO"),
        (ICON_PRINT, "SD PRNT"),
        (ICON_SETUP, "SETUP"),
    ]
    for (x0, y0), (rows, lbl) in zip(MAINMENU_ICON_COORDS, items):
        _draw_icon_card(c, x0, y0, rows, lbl, selected=False)

    # Lower-right decorative DMG cartridge badge (replaces empty Games/Music slots 4 & 5)
    bx, by, bw, bh = 116, 128, 190, 88
    c.rect(bx, by, bw, bh, DMG_MID1)
    c.frame(bx, by, bw, bh, 2, DMG_DARK)
    c.rect(bx + 2, by + 2, bw - 4, 18, DMG_DARK)
    c.draw_text("GB PRINTER ED.", bx + bw // 2, by + 4, scale=2, fg=DMG_LIGHT, center=True)
    c.draw_sprite(ORCA_DMG, bx + 10, by + 26, 3, PAL_DMG)
    c.draw_text("384 DOT", bx + 138, by + 32, scale=2, fg=DMG_DARK, center=True)
    c.draw_text("THERMAL", bx + 138, by + 54, scale=2, fg=DMG_MID2, center=True)
    return c.to_bmp24()


def make_gb_blank_icon_bmp() -> bytes:
    """Solid DMG olive-green tile to visually hide removed Games/Music slots."""
    c = CanvasRGB(96, 96, DMG_LIGHT)
    for y in range(0, 96, 4):
        for x in range(0, 96, 4):
            c.px(x, y, DMG_MID1)
    return c.to_bmp24()


def make_gb_bg_canvas(title: str = "GAME BOY CAMERA", subtitle: str = None) -> CanvasRGB:
    c = CanvasRGB(320, 240, DMG_LIGHT)
    # Subtle authentic DMG LCD pixel grid
    for y in range(0, 240, 4):
        for x in range(0, 320, 4):
            c.px(x, y, DMG_MID1)
    # Double pixel frame
    c.frame(4, 4, 312, 232, 3, DMG_DARK)
    c.frame(9, 9, 302, 222, 1, DMG_MID2)
    # Top header bar
    c.rect(10, 10, 300, 22, DMG_DARK)
    c.draw_text(title, 160, 14, scale=2, fg=DMG_LIGHT, center=True)
    if subtitle:
        c.rect(10, 212, 300, 18, DMG_MID2)
        c.draw_text(subtitle, 160, 214, scale=2, fg=DMG_LIGHT, center=True)
    return c


def make_gb_boot_canvas() -> CanvasRGB:
    c = make_gb_bg_canvas("GAME BOY CAMERA", "PRINTER EDITION")
    # Breaching pixel Orca on left
    c.draw_sprite(ORCA_DMG, 24, 72, 4, PAL_DMG)
    # Pixel wave bar under Orca
    for x in range(18, 302, 8):
        c.rect(x, 152, 5, 3, DMG_MID2)
        c.rect(x + 3, 155, 5, 3, DMG_DARK)
    # Chunky "ORCA" + "CAM" on right
    c.draw_text("ORCA", 222, 66, scale=4, fg=DMG_DARK, center=True)
    c.draw_text("CAM", 222, 108, scale=4, fg=DMG_MID2, center=True)
    c.draw_text("READY TO SHOOT & PRINT", 160, 174, scale=2, fg=DMG_DARK, center=True)
    return c


def make_gb_shutdown_canvas() -> CanvasRGB:
    c = make_gb_bg_canvas("ORCA GB CAMERA", "POWER OFF")
    c.draw_sprite(ORCA_DMG, 112, 62, 4, PAL_DMG)
    c.draw_text("SEE YOU!", 160, 156, scale=3, fg=DMG_DARK, center=True)
    return c


GB_BORDER_RES_IDS = list(range(1, 18)) + [20, 25, 38, 39]


def get_gb_borders_overrides() -> dict:
    """Returns {res_id: jpeg_bytes} for all 21 authentic Game Boy Camera 640x360 borders."""
    ov = {}
    bdir = os.path.join(ASSETS_DIR, "borders")
    if os.path.isdir(bdir):
        for i in GB_BORDER_RES_IDS:
            p = os.path.join(bdir, f"res_{i:02d}.jpg")
            if os.path.isfile(p):
                ov[i] = open(p, "rb").read()
    return ov


def get_gb_theme_overrides() -> dict:
    """
    Returns {res_idx: bytes} for the complete Game Boy DMG UI Theme:
      - res_38..41: Shoot, Video, Print/View, Setup SELECTED 96x96 DMG BMPs
      - res_42..43: Blank DMG olive tiles (removed Games & Music slots)
      - res_44:     Main Menu 320x240 DMG LCD background BMP (with all 4 unselected icons baked in!)
      - res_70:     Boot Logo (Power-On) 320x240 DMG JPEG
      - res_69:     Shutdown Logo (Power-Off) 320x240 DMG JPEG
      - res_73/76/77: UI & Settings 320x240 DMG JPEGs
    """
    # Exact slot -> resource index table verified at printercam.Bin @ 0x0206A4E0:
    #   slot 0 (SHOOT)=40, slot 1 (VIDEO)=43, slot 2 (SD PRNT)=41, slot 3 (SETUP)=42,
    #   slot 4 (hidden Games)=39, slot 5 (hidden Music)=38
    ov = {
        40: make_gb_icon_bmp(ICON_SHOOT, "SHOOT"),
        43: make_gb_icon_bmp(ICON_VIDEO, "VIDEO"),
        41: make_gb_icon_bmp(ICON_PRINT, "SD PRNT"),
        42: make_gb_icon_bmp(ICON_SETUP, "SETUP"),
        44: make_gb_mainmenu_bg_bmp(),
    }
    if os.path.isdir(ASSETS_DIR):
        for idx, fn in [
            (70, "boot_320x240.jpg"),
            (69, "shutdown_320x240.jpg"),
            (73, "ui_menu_320x240.jpg"),
            (76, "ui_setup_320x240.jpg"),
            (77, "ui_screen_320x240.jpg"),
        ]:
            p = os.path.join(ASSETS_DIR, fn)
            if os.path.isfile(p):
                ov[idx] = open(p, "rb").read()
    return ov
