"""
2512J / AX3295B Thermal Printer Camera OR1K Custom Firmware Patcher.
Completely independent of the JT5295 SDK (reuses only the generic OR1K assembler,
filter catalog, and retro date stamp font renderer).
"""
import os
import shutil
import struct
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from sdk.date_fonts import DATE_STAMP_STYLES, _render_7seg_large, _render_small, _render_vhs_large
from sdk.filters import (
    BAYER_4X4,
    build_lut_for_filter,
    make_test_scene_nv12,
    nv12_to_rgb,
    pack_preset,
    write_png,
)
from sdk.or1k import Or1kAsm, simulate_or1k
from sdk.patcher import FONT_CHARS, encode_label_glyphs, pack_font_table

from .firmware import (
    AUDIO_BOOT_SHUTDOWN_INDICES,
    AUDIO_MUTE_INDICES,
    BASE_SDRAM,
    FLASH_SDRAM_BASE,
    GAME_RESOURCE_INDICES,
    LANG_RESOURCE_INDEX,
    MUSIC_RESOURCE_INDICES,
    PCFW_META_FLASH,
    PCFW_META_SIZE,
    SECTOR_SIZE,
    apply_printer_resource_overrides,
    extract_printer_resource,
    make_silent_wav_16k,
    make_tiny_bmp_stub,
    strip_languages_to_english,
)
from .gb_theme import GB_BORDER_RES_IDS, get_gb_borders_overrides, get_gb_theme_overrides

# Verified SDRAM addresses in printercam.Bin (2512J / Ax3295B 4 MiB)
HOOK_ADDR = 0x02020060          # Inside effect_dispatch (0x0201FFEC..0x020201BC)
SHARED_DATA_ADDR = 0x02020078   # 272 bytes free inside old effect_dispatch (up to 0x02020188)
EPILOGUE_ADDR = 0x02020188      # D-cache flush + epilogue in effect_dispatch

USEREFFECT_ADDR = 0x020534B0    # 6,420 B isolated usereffect region (up to 0x02054DC4)
USEREFFECT_END = 0x02054DC4
GAME_CODE_ADDR = 0x0201BA60     # 13,064 B dead Game SDRAM (up to 0x0201ED68) when Games hidden!
GAME_CODE_END = 0x0201ED68

# Photo Mode UP/DOWN filter cycling bounds in printercam.Bin
PHOTO_DOWN_LIMIT_ADDR = 0x02009C78  # l.sfgtui r3, 4 -> num_filters - 2
PHOTO_UP_WRAP_ADDR = 0x0200A03C     # l.addi r3, r0, 5 -> num_filters - 1

# Main Menu item count bounds (0=Photo, 1=Video, 2=Playback/Print, 3=Settings, 4=Games, 5=Music)
MAINMENU_DN_LIMIT_ADDR = 0x02015834 # l.sfgtui r3, 4 -> 2 (cycles 0..3 only!)
MAINMENU_UP_WRAP_ADDR = 0x020157BC  # l.addi r2, r0, 5 -> 3
MAINMENU_OPEN_CLAMP_ADDR = 0x0201598C # l.sfleui r3, 5 -> 3

# Photo Mode Short-Press UP/DOWN (Filters ONLY: Normal <-> 0..N-1) & Hold UP/DOWN (Borders ONLY: OFF <-> #1..#17)
PHOTO_SHORT_DOWN_ADDR = 0x02009BD8      # Short-press DOWN entry (r2=r18=SysCtrl, exits via 0x02009D28)
PHOTO_SHORT_DOWN_DONE = 0x02009D28
PHOTO_SHORT_UP_ADDR = 0x02009EEC        # Short-press UP entry (r2=r14=SysCtrl, exits via 0x0200A044)
PHOTO_SHORT_UP_DONE = 0x0200A044
PHOTO_HOLD_DOWN_ZOOM_ADDR = 0x02009DA8  # Inside DOWN long-press (returns via 0x02009E04)
PHOTO_HOLD_DOWN_DONE_ADDR = 0x02009E04
PHOTO_HOLD_UP_ZOOM_ADDR = 0x0200A088    # Inside UP long-press (returns via 0x0200A0E0)
PHOTO_HOLD_UP_DONE_ADDR = 0x0200A0E0
PHOTO_DOWN_AF_REL_ADDR = 0x02009B98     # DOWN release when SysCtrl[117]==1 -> clear & exit (kills AF trigger!)
PHOTO_DOWN_EXIT_ADDR = 0x02009E14
PHOTO_UP_AF_REL_ADDR = 0x02009EAC       # UP release when SysCtrl[117]==1 -> clear & exit (kills AF trigger!)
PHOTO_UP_EXIT_ADDR = 0x0200A0F0
PRINTER_PHOTO_POST_CALL = 0x0204BD64    # End of printer_print_photo (reload border overlay so it never glitches!)
PRINTER_POST_ORIG_FUNC = 0x02003EE4
PHOTO_500MS_TBL_ENTRY = 0x020796F0      # Photo Mode msg=0x0B (1s UI thread tick) -> 0x02008564
PHOTO_500MS_ORIG_FUNC = 0x02008564
PHOTO_OPEN_TBL_ENTRY = 0x02079678       # Photo Mode msg=0x10 (SYS_OPEN_WINDOW) -> 0x02008DF8
PHOTO_OPEN_ORIG_FUNC = 0x02008DF8

# menuItemWindow Back (msg 0x20) & Menu (msg 0x22) hooks so Print Menu exits to Camera Mode, NOT Main Menu!
MENU_ITEM_CUR_PTR_ADDR = 0x02081330     # current menu* pointer inside menuItemWindow
MENU_ITEM_BACK_HOOK = 0x02011E74        # l.addi r3, r0, 6; l.jal 0x02006C70 -> print_menu_back_hook
MENU_ITEM_BACK_CONT = 0x02011E7C        # continue stock Setup Back path
MENU_ITEM_BACK_DONE = 0x02011E9C        # return from menuItemWindow msg 0x20
MENU_ITEM_MENU_HOOK = 0x02011E10        # l.addi r3, r0, 6; l.jal 0x02006C70 -> print_menu_menu_hook
MENU_ITEM_MENU_CONT = 0x02011E18        # continue stock Setup Menu path
MENU_ITEM_MENU_DONE = 0x02011E38        # return from menuItemWindow msg 0x22
TASK_START_FUNC = 0x02006C70
WIN_DESTROY_FUNC = 0x02025804

# Video Mode UP/DOWN key hooks (add all custom filters to Video Mode!)
VIDEO_DOWN_KEY_ADDR = 0x0200F6A0        # inside videoKeyMsgDown (r2 = key event: 0=press)
VIDEO_DOWN_EXIT_ADDR = 0x0200F840
VIDEO_UP_KEY_ADDR = 0x0200F88C          # inside videoKeyMsgUp (r2 = key event: 0=press)
VIDEO_UP_EXIT_ADDR = 0x0200FA2C

# Photo Mode Printer Button (msg 0x21 @ 0x020092D0): short press=toggle print, HOLD (r2==1)=open Print Menu!
PHOTO_PRINT_BTN_CHK = 0x020092F4        # l.sfnei r2, 0; l.bf 0x020093B8 -> jump to print_btn_dispatch
PHOTO_PRINT_BTN_SHORT = 0x020092FC      # original short-press toggle path
PHOTO_PRINT_BTN_EXIT = 0x020093B8       # return from msg 0x21 handler

# SD Print (Playback Mode) Printer Button (msg 0x21 @ 0x0200BB5C): short press=print, HOLD (r14==1)=open Print Menu!
PLAYBACK_PRINT_BTN_CHK = 0x0200BBA8     # l.sfnei r14, 0; l.bf 0x0200BCA4 -> jump to pb_print_btn_dispatch
PLAYBACK_PRINT_BTN_SHORT = 0x0200BBB0   # original short-press print path
PLAYBACK_PRINT_BTN_EXIT = 0x0200BCA4    # return from Playback msg 0x21 handler

# USB Mode Select (taskUsbDeviceOpen @ 0x0200D85C): USB Print / Data Transfer / Webcam Mode (with live filters!)
USB_MODE_OVERRIDE_ADDR = 0x0200D8A0     # right after r2=(SD!=4) computed, before r2==0/1 branch
USB_OPEN_REG_CALL = 0x0200D920          # l.jal 0x0200628C (registers USB msg table 0x02079FD4)
USB_DEV_CLOSE_FUNC = 0x0200D7EC         # taskUsbDeviceClose() -> uninit USB + free buffers
USB_DEV_OPEN_FUNC = 0x0200D85C          # taskUsbDeviceOpen(0) -> init UVC/MSC + usb_dev_init(r2)!
USB_DEV_UNINIT_FUNC = 0x0203F560        # usb_dev_uninit() -> drops D+ for clean Windows PnP detach!
MSG_DEAL_REG_FUNC = 0x0200628C
TASK_ID_USB_DEVICE = 9
USB_MSG_01_ORIG = 0x0200D7BC
USB_MSG_02_ORIG = 0x0200DAE8
USB_MSG_0A_ORIG = 0x0200D998
USB_MSG_26_ORIG = 0x0200D7D4
UI_OPEN_WINDOW_FUNC = 0x0201343C        # uiOpenWindow(win, argc, menu_ptr)
MENU_ITEM_WINDOW_ADDR = 0x0207A9AC      # stock Settings/Menu window descriptor
STOCK_OPT_PRINT_MODE = 0x0207935C       # stock cfg=38 (Grayscale / Dot Matrix, 2 options)
STOCK_OPT_PRINT_DENS = 0x0207936C       # stock cfg=37 (Print Density, 3 options)
BORDER_RES_TABLE_ADDR = 0x02079700      # 17x uint32 resource IDs (res_01..res_17)
BORDER_LOAD_FUNC = 0x0203E898           # load_photo_frame(res_id)
BORDER_EN1_FUNC = 0x0203EC34            # photo_frame_enable(0/1)
BORDER_EN2_FUNC = 0x02045EA4            # csi_frame_enable(8, 0/1)
BORDER_CLEAR_FUNC = 0x0203EB90          # photo_frame_clear()
CSI_PAUSE_FUNC = 0x0200D0C0             # called before border load in stock 0x02009B70
CSI_BUSY_FUNC = 0x02043068              # returns 1 while CSI/MJPEG hardware is busy

# Photo capture border compositing checks (stock checks SysCtrl[97]==3 -> patch to SysCtrl[102]!=0 so borders stack on filters!)
CAPTURE_BORDER_CHK1 = 0x020074B0        # l.lbz r2, 97(r20); l.sfeqi r2, 3 -> l.lbz r2, 102(r20); l.sfnei r2, 0
CAPTURE_BORDER_CHK2 = 0x02007880        # l.lbz r2, 97(r14); l.sfeqi r2, 3 -> l.lbz r2, 102(r14); l.sfnei r2, 0
# Live preview border blit sites (stock jumps over 0x0203EC7C when filter active, and requires SysCtrl[97]==3!)
# Patching to fall through lets 0x0203EC7C draw the active GBC border ON TOP of any live filter preview!
LIVE_BORDER_SITE1 = 0x02007060          # 4 insns: nop, nop, nop, lwz r3, 4(r2)
LIVE_BORDER_SITE2 = 0x02007EF8          # 3 insns: nop, nop, nop (0x02007F04 already lwz r3, 4(r2))
LIVE_BORDER_SITE3 = 0x02007F78          # 3 insns: nop, nop, nop (0x02007F84 already lwz r3, 4(r2))
# Hardware chroma_blit (0x0203E6F0) transparency threshold: stock skips Y <= 26 (making black borders invisible!)
# Lower to Y <= 6 so #101010 (Y=16) is 100% opaque JET BLACK while #000000 (Y=0) stays 100% transparent!
CHROMA_KEY_THRESH_ADDR = 0x0203E7D0     # l.sfleui r11, 26 -> l.sfleui r11, 6

# DestBin.bin SD updater cleanup (delete DestBin.bin after successful flash before PowerOff!)
DESTBIN_POWEROFF_CALL = 0x02017980      # l.jal 0x0200C854 -> l.jal destbin_cleanup_and_poweroff
DESTBIN_STR_ADDR = 0x0206A530           # "DestBin.bin"
FATFS_UNLINK_FUNC = 0x02065560          # f_unlink(const TCHAR *path)
POWEROFF_HELPER_FUNC = 0x0200C854

# USB Direct Print hook (inside taskUsbDeviceClose @ 0x0200D844, right after SD remount!)
USB_CLOSE_REMOUNT_CALL = 0x0200D844     # l.jal 0x02003B28 -> l.jal usb_direct_print_hook
SD_REMOUNT_FUNC = 0x02003B28
FS_OPEN_FUNC = 0x02060A80               # open(path, flags)
FS_CLOSE_FUNC = 0x02060B48              # close(fd)
PRINTER_PLAYBACK_FUNC = 0x0204BD90      # printer_print_playback(fd, density, mode, flag)

# USB-plugged thermal printing block checks (l.bf -> l.j unlocks printing while plugged into USB!)
USB_PRINT_PHOTO_BRANCH = 0x02009920     # l.bf 0x02009958 (0x1000000E) -> l.j (0x0000000E)
USB_PRINT_PLAYBACK_BRANCH = 0x0200C468  # l.bf 0x0200C49C (0x1000000D) -> l.j (0x0000000D)

# Power-Off infinite halt loop on USB 5V (0x0200C908)
POWEROFF_HALT_ADDR = 0x0200C908
SYSCTRL_ADDR = 0x02084600
DEV_IOCTRL_ADDR = 0x0200233C
DELAY_MS_ADDR = 0x02027314

# Thermal Printer prep (histogram stretch) & dither (Floyd-Steinberg) call sites
PRINTER_PREP_FUNC = 0x0204B914
PRINTER_DITHER_FUNC = 0x0204B694
# 0x0204BAC0 = REAL Photo Mode print function (called from 0x02009994!)
PRINTER_FILE_PREP_CALL = 0x0204BBC8
PRINTER_FILE_DITHER_CALL = 0x0204BBE8
PRINTER_FILE_POST_CALL = 0x0204BC5C
# 0x0204BC90 = Secondary Photo print function
PRINTER_PHOTO_PREP_CALL = 0x0204BCEC
PRINTER_PHOTO_DITHER_CALL = 0x0204BD0C
# 0x0204BD90 = Playback / SD Card / USB Direct print function
PRINTER_PLAYBACK_DITHER_CALL = 0x0204BE18

# Settings Menu (menuPage @ 0x0207921C, 15 stock items @ 0x02079230, configValue[0..126] @ 0x0207CE00)
SETTINGS_MENUPAGE_ADDR = 0x0207921C
SETTINGS_ORIG_ITEMS_ADDR = 0x02079230
SETTINGS_ORIG_ITEM_COUNT = 15
CONFIG_VALUE_BASE = 0x0207CE00
CFG_ID_ASPECT = 101
CFG_ID_UV_SWAP = 102
CFG_ID_DITHER = 103
CFG_ID_GBC_PRINT = 104
CFG_ID_PRINT_TONE = 105
CFG_ID_PRINT_RATIO = 106
CFG_ID_PIXEL_SIZE = 107
CFG_ID_PRINT_PREV = 108
CFG_ID_BORDER = 109
CFG_ID_USB_MODE = 112
CFG_ID_PRINT_NEG = 115
CFG_ADDR_ASPECT = CONFIG_VALUE_BASE + CFG_ID_ASPECT * 4      # 0x0207CF94
CFG_ADDR_UV_SWAP = CONFIG_VALUE_BASE + CFG_ID_UV_SWAP * 4    # 0x0207CF98
CFG_ADDR_DITHER = CONFIG_VALUE_BASE + CFG_ID_DITHER * 4      # 0x0207CF9C
CFG_ADDR_GBC_PRINT = CONFIG_VALUE_BASE + CFG_ID_GBC_PRINT * 4 # 0x0207CFA0
CFG_ADDR_PRINT_TONE = CONFIG_VALUE_BASE + CFG_ID_PRINT_TONE * 4 # 0x0207CFA4
CFG_ADDR_PRINT_RATIO = CONFIG_VALUE_BASE + CFG_ID_PRINT_RATIO * 4 # 0x0207CFA8
CFG_ADDR_PIXEL_SIZE = CONFIG_VALUE_BASE + CFG_ID_PIXEL_SIZE * 4 # 0x0207CFAC
CFG_ADDR_PRINT_PREV = CONFIG_VALUE_BASE + CFG_ID_PRINT_PREV * 4 # 0x0207CFB0
CFG_ADDR_BORDER = CONFIG_VALUE_BASE + CFG_ID_BORDER * 4         # 0x0207CFB4
CFG_ADDR_BORDER_PREV = CONFIG_VALUE_BASE + 110 * 4              # 0x0207CFB8 (tracks last applied border)
CFG_ADDR_BOOT_INIT = CONFIG_VALUE_BASE + 111 * 4                # 0x0207CFBC (one-time boot defaults flag)
CFG_ADDR_USB_MODE = CONFIG_VALUE_BASE + CFG_ID_USB_MODE * 4     # 0x0207CFC0 (USB Print / Data Transfer / Webcam)
CFG_ADDR_USB_PROMPT = CONFIG_VALUE_BASE + 113 * 4               # 0x0207CFC4 (1 = USB mode menu already shown this plug)
CFG_ADDR_USB_PREV = CONFIG_VALUE_BASE + 114 * 4                 # 0x0207CFC8 (last active USB mode for change detection)
CFG_ADDR_PRINT_NEG = CONFIG_VALUE_BASE + CFG_ID_PRINT_NEG * 4   # 0x0207CFCC (Negative print invert: Off / On)
CFG_ADDR_TIMESTAMP = CONFIG_VALUE_BASE + 16 * 4                 # 0x0207CE40 (Date Stamp ON/OFF)
CFG_ADDR_KEYSOUND = CONFIG_VALUE_BASE + 23 * 4                  # 0x0207CE5C (Key Sound ON/OFF)
CFG_ADDR_PHOTO_RES = CONFIG_VALUE_BASE + 26 * 4                 # 0x0207CE68 (Photo Resolution -> locked to native 1MP!)
STOCK_STR_OFF = 0x81000015                                      # Stock R_ID_STR_COM_OFF
STOCK_STR_NATIVE_RES = 0x81000093                               # Native sensor resolution (no fake 20MP upscaling!)

# Hardware MJPEG Watermark Color & Font Tables in printercam.Bin
WM_COLOR_Y_SDRAM = 0x0203827C
WM_COLOR_U_SDRAM = 0x0203828C
WM_COLOR_V_SDRAM = 0x02038298
WM_FONT_TABLE_MAIN = 0x0207CACC     # font_id=0/3 main pointer table in printercam.Bin

MAX_FILTERS_STANDARD = 22
MAX_FILTERS_EXPANDED = 32           # When strip_games=True reclaims 13 KB Game SDRAM!

DITHER_TO_ID = {"off": 0, "soft": 1, "medium": 2, "strong": 3}


def assemble_printer_extensions(
    raw: bytes,
    selected_filters: list,
    ext_addr: int,
    ext_end: int,
) -> tuple:
    """
    Assembles 2512J-specific runtime extensions at `ext_addr`:
      1. `poweroff_usb_wait`: replaces stock infinite halt at 0x0200C908 so pressing
         Power while plugged into USB 5V cleanly reboots instead of freezing.
      2. `printer_prep_hook` & `printer_dither_hook`: preserves Game Boy Camera (and any
         dithered filter's) crisp Bayer dithering during thermal printing instead of
         re-dithering with Floyd-Steinberg. Controlled by Settings -> GBC Print.
      3. Relocated 19-item Settings Menu (15 stock + GBC Print, Filter Dither, Proportions, UV Swap).
    """
    a = Or1kAsm(ext_addr)

    # --- 1. Power-Off USB Wake/Reboot Helper ---
    a.label("poweroff_usb_wait")
    a.addi(3, 0, 50)
    a.jal(DELAY_MS_ADDR)
    a.mov32(6, SYSCTRL_ADDR)
    a.lbs(3, 22, 6)                 # SysCtrl[22] = key device fd
    a.mov32(4, 0x2000000D)          # DEV_KEY_POWER_READ
    a.ori(5, 1, 0)                  # &val on stack (allocated by PowerOff_helper)
    a.jal(DEV_IOCTRL_ADDR)
    a.lwz(3, 0, 1)
    a.sfeqi(3, 0)
    a.bf("poweroff_usb_wait")
    a.j(BASE_SDRAM)                 # Power key pressed on USB 5V -> clean warm reboot!

    # --- 2. On-Camera Thermal Print Dither & Tone Hooks (Photo Print + SD Card Playback Print!) ---
    # Print Dither modes (CFG_ADDR_GBC_PRINT):
    #   Auto Exact (default) -> 1-Bit Crisp when dithered filter active (SysCtrl[97]==2), else Stock
    #   GBC Bayer 4x4        -> Ordered 4x4 Game Boy Bayer dithering on ANY photo or SD card image!
    #   1-Bit Crisp          -> Clean 1-bit threshold (y < 128 ? 0 : 255) for pixel art / pre-dithered SD prints
    #   Stock Dither         -> Stock AX3295B Floyd-Steinberg thermal dither
    # Print Tone modes (CFG_ADDR_PRINT_TONE): Normal / Lighter (+28) / Darker (-28) / High Contrast (1.5x)

    # 2a. printer_prep_hook(r3=buf, r4=w, r5=h):
    #   - Margin-free printout cropping supporting BOTH orientations:
    #       * Portrait buffer (w=384, h=672, h > w): strips top/bottom black bars in-place & updates 6(r1) = new_h!
    #       * Landscape buffer (w=672, h=384, w > h): strips left/right black bars in-place & updates 4(r1) = new_w!
    #   - Target long-edge length from Print Ratio (or Auto Fit from active border / Proportions):
    #       * 1:1 Square -> short_edge (384x384, ZERO black margins!)
    #       * GBC 10:9   -> (long_edge * 5) >> 3 (420x384 or 384x420, ZERO black margins!)
    #       * 4:3 Photo  -> 512 (512x384 or 384x512)
    #       * 3:2        -> 576 (576x384 or 384x576)
    #       * Full 16:9  -> no crop (672)
    a.label("printer_prep_hook")
    # Find short_edge (r12) and long_edge (r13) regardless of whether w>h or h>w!
    a.sfgtu(4, 5)
    a.bf("pr_w_gt_h")
    a.ori(12, 4, 0)                 # short = w (384)
    a.ori(13, 5, 0)                 # long  = h (672)
    a.j("pr_calc_target")
    a.label("pr_w_gt_h")
    a.ori(12, 5, 0)                 # short = h (384)
    a.ori(13, 4, 0)                 # long  = w (672)

    a.label("pr_calc_target")
    a.sfeq(12, 13)                  # already square -> skip crop
    a.bf("prep_after_crop")
    a.addi(6, 0, 0)                 # r6 = target new_long (0 = no crop)

    # Check explicit Settings -> Print Ratio (CFG_ADDR_PRINT_RATIO)
    # Default (when unset/0 or STR_PRATIO_GBC) = GBC 10:9 (420px)!
    a.mov32(7, CFG_ADDR_PRINT_RATIO)
    a.lwz(8, 0, 7)
    a.mov32(15, "STR_PRATIO_FULL")
    a.sfeq(8, 15)
    a.bf("prep_after_crop")         # Full 16:9 -> no crop
    a.mov32(15, "STR_PRATIO_SQ")
    a.sfeq(8, 15)
    a.bnf("pr_chk_43")
    a.ori(6, 12, 0)                 # 1:1 Square -> new_long = short (384)
    a.j("pr_do_crop")
    a.label("pr_chk_43")
    a.mov32(15, "STR_PRATIO_43")
    a.sfeq(8, 15)
    a.bnf("pr_chk_auto")
    a.addi(6, 0, 512)               # 4:3 -> 512
    a.j("pr_do_crop")
    a.label("pr_chk_auto")
    a.mov32(15, "STR_PRATIO_AUTO")
    a.sfeq(8, 15)
    a.bf("pr_auto")
    # Default / GBC 10:9 -> (long*5)>>3 (420)
    a.slli(6, 13, 2); a.add(6, 6, 13); a.srli(6, 6, 3)
    a.j("pr_do_crop")

    # Auto Fit: check active border (SysCtrl[102]!=0) first, then active Proportions setting!
    a.label("pr_auto")
    a.mov32(7, SYSCTRL_ADDR)
    a.lbz(8, 102, 7)                # SysCtrl[102] = active GBC border
    a.sfeqi(8, 0)
    a.bf("pr_auto_aspect")
    a.slli(6, 13, 2); a.add(6, 6, 13); a.srli(6, 6, 3)  # Active GBC border -> 420 (10:9)
    a.j("pr_do_crop")
    a.label("pr_auto_aspect")
    a.mov32(7, CFG_ADDR_ASPECT)
    a.lwz(8, 0, 7)
    a.mov32(15, "STR_SQ")
    a.sfeq(8, 15)
    a.bnf("pr_auto_43")
    a.ori(6, 12, 0)                 # Proportions=1:1 GBC -> 384x384 square!
    a.j("pr_do_crop")
    a.label("pr_auto_43")
    a.mov32(15, "STR_4_3")
    a.sfeq(8, 15)
    a.bnf("pr_auto_32")
    a.addi(6, 0, 512)               # Proportions=4:3 -> 512
    a.j("pr_do_crop")
    a.label("pr_auto_32")
    a.mov32(15, "STR_3_2")
    a.sfeq(8, 15)
    a.bnf("prep_after_crop")
    a.addi(6, 0, 576)               # Proportions=3:2 -> 576

    a.label("pr_do_crop")
    a.sfeqi(6, 0)
    a.bf("prep_after_crop")
    a.sfgeu(6, 13)                  # if new_long >= long, skip
    a.bf("prep_after_crop")

    # Dispatch based on orientation: h > w (384x672) vs w > h (672x384)!
    a.sfgtu(4, 5)
    a.bf("pr_crop_w")

    # --- Portrait crop (w=384, h=672 -> w=384, h=new_h): strip top & bottom black bars! ---
    a.sub(7, 5, 6)                  # h - new_h
    a.srli(7, 7, 1)                 # y0 = (h - new_h) >> 1 (e.g. 144)
    a.mul(7, 7, 4)                  # byte offset = y0 * w
    a.add(12, 3, 7)                 # src = buf + y0 * w
    a.ori(8, 3, 0)                  # dst = buf
    a.mul(13, 6, 4)                 # total bytes = new_h * w
    a.add(13, 3, 13)                # dst_end = buf + new_h * w
    a.label("crop_h_loop")
    a.sfltu(8, 13)
    a.bnf("crop_h_done")
    a.lwz(15, 0, 12)
    a.sw(0, 8, 15)
    a.addi(8, 8, 4)
    a.addi(12, 12, 4)
    a.j("crop_h_loop")
    a.label("crop_h_done")
    a.ori(5, 6, 0)                  # update r5 = new_h
    a.sb(6, 1, 6)                   # update caller's uint16 6(r1) = new_h (low byte)
    a.srli(7, 6, 8)
    a.sb(7, 1, 7)                   # high byte so dither & thermal head print exact new_h!
    a.j("prep_after_crop")

    # --- Landscape crop (w=672, h=384 -> w=new_w, h=384): strip left & right black bars! ---
    a.label("pr_crop_w")
    a.sub(7, 4, 6)                  # w - new_w
    a.srli(7, 7, 1)                 # r7 = x0 (strip equal left/right margins!)
    a.ori(8, 3, 0)                  # r8 = dst_ptr
    a.add(12, 3, 7)                 # r12 = src_row_ptr = buf + x0
    a.addi(13, 0, 0)                # r13 = y
    a.label("crop_y_loop")
    a.sfeq(13, 5)
    a.bf("crop_done")
    a.ori(15, 12, 0)                # r15 = src_ptr
    a.addi(17, 0, 0)                # r17 = x (0..new_w-1)
    a.label("crop_x_loop")
    a.sfeq(17, 6)
    a.bf("crop_y_next")
    a.lbz(19, 0, 15)
    a.sb(0, 8, 19)
    a.addi(8, 8, 1)
    a.addi(15, 15, 1)
    a.addi(17, 17, 1)
    a.j("crop_x_loop")
    a.label("crop_y_next")
    a.add(12, 12, 4)                # src_row_ptr += old_w
    a.addi(13, 13, 1)
    a.j("crop_y_loop")
    a.label("crop_done")
    a.ori(4, 6, 0)                  # update r4 = new_w
    a.sb(4, 1, 6)                   # update caller's uint16 4(r1) = new_w (low byte)
    a.srli(7, 6, 8)
    a.sb(5, 1, 7)                   # high byte so dither & thermal printer use exact cropped width!

    a.label("prep_after_crop")
    # Check Print Style (CFG_ADDR_GBC_PRINT):
    #   - GBC 1-Bit (DEFAULT!) -> skip histogram stretch (handled by printer_dither_hook's crisp GBC Bayer 4x4!)
    #   - GBC 4-Shade -> thermal-calibrated 4-shade Bayer pixelizer ({0, 108, 188, 255})
    #   - 1:1 Screen -> clamp darks (<48->0) / lights (>220->255), keep exact screen mid-shades
    #   - 1-Bit Crisp -> skip histogram stretch (handled by printer_dither_hook)
    #   - Stock -> stock printer_prep (0x0204B914)
    a.mov32(6, CFG_ADDR_GBC_PRINT)
    a.lwz(7, 0, 6)
    a.mov32(8, "STR_GBPRINT_STOCK")
    a.sfeq(7, 8)
    a.bf("prep_stock")
    a.mov32(8, "STR_GBPRINT_4SHADE")
    a.sfeq(7, 8)
    a.bf("prep_run_4shade")
    a.mov32(8, "STR_GBPRINT_AUTO")
    a.sfeq(7, 8)
    a.bnf("prep_exact")

    # 1:1 Screen: keep exact screen pixels, just crush border/shadow (<48) -> 0 and white (>220) -> 255!
    a.mul(6, 4, 5)                  # total pixels = w * h
    a.ori(7, 3, 0)                  # ptr = buf
    a.add(6, 3, 6)                  # end = buf + w*h
    a.addi(15, 0, 255)
    a.label("p11_loop")
    a.sfltu(7, 6)
    a.bnf("prep_exact")
    a.lbz(8, 0, 7)
    a.sfltsi(8, 48)
    a.bnf("p11_chk_hi")
    a.sb(0, 7, 0)                   # pure solid black (0)
    a.j("p11_next")
    a.label("p11_chk_hi")
    a.sfgtsi(8, 220)
    a.bnf("p11_next")
    a.sb(0, 7, 15)                  # pure paper white (255)
    a.label("p11_next")
    a.addi(7, 7, 1)
    a.j("p11_loop")

    a.label("prep_run_4shade")

    # Default / GBC 4-Shade: run authentic chunky px-block 4-shade Game Boy Bayer in-place on buf(r3, r4=w, r5=h)!
    # Read Pixel Size (CFG_ADDR_PIXEL_SIZE): default 3 (True GBC 128px on 384-dot paper!), or 1, 2, 4.
    a.addi(1, 1, -28)
    a.sw(0, 1, 14)
    a.sw(4, 1, 16)
    a.sw(8, 1, 18)
    a.sw(12, 1, 20)
    a.sw(16, 1, 22)
    a.sw(20, 1, 24)
    a.sw(24, 1, 9)

    a.addi(22, 0, 3)                # r22 = px_size (default 3 = True 128px Game Boy Camera!)
    a.mov32(6, CFG_ADDR_PIXEL_SIZE)
    a.lwz(7, 0, 6)
    a.mov32(8, "STR_PX_2")
    a.sfeq(7, 8)
    a.bnf("px_chk_4")
    a.addi(22, 0, 2)
    a.j("px_ready")
    a.label("px_chk_4")
    a.mov32(8, "STR_PX_4")
    a.sfeq(7, 8)
    a.bnf("px_chk_1")
    a.addi(22, 0, 4)
    a.j("px_ready")
    a.label("px_chk_1")
    a.mov32(8, "STR_PX_1")
    a.sfeq(7, 8)
    a.bnf("px_ready")
    a.addi(22, 0, 1)
    a.label("px_ready")

    # Read Print Tone -> r24: 0=Normal, 24=Lighter, -24=Darker, 1000=High Contrast
    a.addi(24, 0, 0)
    a.mov32(6, CFG_ADDR_PRINT_TONE)
    a.lwz(7, 0, 6)
    a.mov32(8, "STR_PTONE_LIGHT")
    a.sfeq(7, 8)
    a.bnf("p4_chk_dark")
    a.addi(24, 0, 24)
    a.j("p4_tone_ok")
    a.label("p4_chk_dark")
    a.mov32(8, "STR_PTONE_DARK")
    a.sfeq(7, 8)
    a.bnf("p4_chk_hi")
    a.addi(24, 0, -24)
    a.j("p4_tone_ok")
    a.label("p4_chk_hi")
    a.mov32(8, "STR_PTONE_HICON")
    a.sfeq(7, 8)
    a.bnf("p4_tone_ok")
    a.addi(24, 0, 1000)
    a.label("p4_tone_ok")

    # Block loop: by_px = 0, px, 2*px... < h; bx_px = 0, px, 2*px... < w
    a.mov32(18, SHARED_DATA_ADDR)   # r18 = BAYER 4x4 (-8..+7)
    a.addi(14, 0, 0)                # r14 = y0 (0, px, 2*px...)
    a.addi(20, 0, 0)                # r20 = block_y index
    a.label("gbc4_by_loop")
    a.sfltu(14, 5)
    a.bnf("gbc4_done")
    a.addi(16, 0, 0)                # r16 = x0 (0, px, 2*px...)
    a.addi(12, 0, 0)                # r12 = block_x index
    a.andi(13, 20, 3)
    a.slli(13, 13, 2)               # r13 = (block_y & 3) << 2

    a.label("gbc4_bx_loop")
    a.sfltu(16, 4)
    a.bnf("gbc4_by_next")
    # Sample pixel at (x0, y0)
    a.mul(6, 14, 4)
    a.add(6, 6, 16)
    a.add(6, 3, 6)
    a.lbz(8, 0, 6)                  # r8 = Y (0..255)

    # Crisp M64282FP Game Boy Camera S-curve: crush darks (<36) to 0, clip lights (>220) to 255!
    # Apply Print Tone (r24) first
    a.sfeqi(24, 0)
    a.bf("gbc4_after_tone")
    a.sfeqi(24, 1000)
    a.bnf("gbc4_add_bias")
    a.addi(7, 8, -128)
    a.srai(15, 7, 1)
    a.add(8, 8, 15)
    a.j("gbc4_after_tone")
    a.label("gbc4_add_bias")
    a.add(8, 8, 24)
    a.label("gbc4_after_tone")

    # Gentle 1.25x contrast stretch so shadows hit pure 0 and highlights hit pure 255
    a.addi(7, 8, -128)
    a.srai(15, 7, 2)
    a.add(8, 8, 15)

    # Pure solid black (<48, covers Y=43 GBC border!) & pure solid white (>220) bypass Bayer completely!
    a.sfltsi(8, 48)
    a.bnf("gbc4_chk_white")
    a.addi(8, 0, 0)
    a.j("gbc4_fill_block")
    a.label("gbc4_chk_white")
    a.sfgtsi(8, 220)
    a.bnf("gbc4_bayer")
    a.addi(8, 0, 255)
    a.j("gbc4_fill_block")

    a.label("gbc4_bayer")
    a.andi(7, 12, 3)
    a.or_(7, 7, 13)                 # ((block_y & 3) << 2) | (block_x & 3)
    a.add(7, 18, 7)
    a.lbs(7, 0, 7)                  # signed Bayer (-8..+7)
    a.slli(7, 7, 2)                 # b * 4 (-32..+28 = exact 4-shade Bayer step!)
    a.add(8, 8, 7)
    a.sfltsi(8, 0)
    a.bnf("gbc4_clamp_hi")
    a.addi(8, 0, 0)
    a.label("gbc4_clamp_hi")
    a.sfgtsi(8, 255)
    a.bnf("gbc4_quant")
    a.addi(8, 0, 255)
    a.label("gbc4_quant")
    # Thermal-calibrated 4-shade Game Boy quantize: q = v >> 6 (0..3) -> {0, 108, 188, 255}
    # (Thermal heads burn dark midtones heavier, so 108 & 188 produce 4 crisp, distinct shades on paper!)
    a.srli(8, 8, 6)
    a.sfeqi(8, 0)
    a.bf("gbc4_fill_block")
    a.sfeqi(8, 1)
    a.bnf("gbc4_q2")
    a.addi(8, 0, 108)
    a.j("gbc4_fill_block")
    a.label("gbc4_q2")
    a.sfeqi(8, 2)
    a.bnf("gbc4_q3")
    a.addi(8, 0, 188)
    a.j("gbc4_fill_block")
    a.label("gbc4_q3")
    a.addi(8, 0, 255)

    # Fill px x px block with solid shade r8!
    a.label("gbc4_fill_block")
    a.addi(7, 0, 0)                 # dy = 0..px-1
    a.label("gbc4_dy_loop")
    a.sfeq(7, 22)
    a.bf("gbc4_bx_next")
    a.add(15, 14, 7)                # yy = y0 + dy
    a.sfgeu(15, 5)
    a.bf("gbc4_bx_next")
    a.mul(17, 15, 4)
    a.add(17, 3, 17)
    a.add(17, 17, 16)               # row_ptr = buf + yy*w + x0
    a.addi(15, 0, 0)                # dx = 0..px-1
    a.label("gbc4_dx_loop")
    a.sfeq(15, 22)
    a.bf("gbc4_dy_next")
    a.add(19, 16, 15)               # xx = x0 + dx
    a.sfgeu(19, 4)
    a.bf("gbc4_dy_next")
    a.sb(0, 17, 8)
    a.addi(17, 17, 1)
    a.addi(15, 15, 1)
    a.j("gbc4_dx_loop")
    a.label("gbc4_dy_next")
    a.addi(7, 7, 1)
    a.j("gbc4_dy_loop")

    a.label("gbc4_bx_next")
    a.add(16, 16, 22)
    a.addi(12, 12, 1)
    a.j("gbc4_bx_loop")

    a.label("gbc4_by_next")
    a.add(14, 14, 22)
    a.addi(20, 20, 1)
    a.j("gbc4_by_loop")

    a.label("gbc4_done")
    a.lwz(14, 0, 1)
    a.lwz(16, 4, 1)
    a.lwz(18, 8, 1)
    a.lwz(20, 12, 1)
    a.lwz(22, 16, 1)
    a.lwz(24, 20, 1)
    a.lwz(9, 24, 1)
    a.addi(1, 1, 28)
    a.label("prep_exact")
    # Apply Print Menu -> Negative (invert 255 - y) if enabled (covers Photo Mode Grayscale & Dot Matrix!)
    a.mov32(6, CFG_ADDR_PRINT_NEG)
    a.lwz(7, 0, 6)
    a.mov32(8, "STR_PNEG_ON")
    a.sfeq(7, 8)
    a.bnf("prep_ret")
    a.mul(6, 4, 5)
    a.ori(7, 3, 0)
    a.add(6, 3, 6)
    a.addi(15, 0, 255)
    a.label("prep_neg_loop")
    a.sfltu(7, 6)
    a.bnf("prep_ret")
    a.lbz(8, 0, 7)
    a.sub(8, 15, 8)
    a.sb(0, 7, 8)
    a.addi(7, 7, 1)
    a.j("prep_neg_loop")
    a.label("prep_ret")
    a.jr(9)
    a.label("prep_stock")
    # If Negative is ON in Stock Dither mode, run stock prep first then invert!
    a.mov32(6, CFG_ADDR_PRINT_NEG)
    a.lwz(7, 0, 6)
    a.mov32(8, "STR_PNEG_ON")
    a.sfeq(7, 8)
    a.bnf("prep_stock_tail")
    a.addi(1, 1, -16)
    a.sw(0, 1, 9); a.sw(4, 1, 3); a.sw(8, 1, 4); a.sw(12, 1, 5)
    a.jal(PRINTER_PREP_FUNC)
    a.lwz(9, 0, 1); a.lwz(3, 4, 1); a.lwz(4, 8, 1); a.lwz(5, 12, 1)
    a.addi(1, 1, 16)
    a.j("prep_exact")
    a.label("prep_stock_tail")
    a.j(PRINTER_PREP_FUNC)

    # 2b. printer_dither_hook(r3=buf, r4=w, r5=h)
    # Default (when unset/0 or STR_GBPRINT_BAYER) = GBC 1-Bit (crisp 2x2-scaled GBC Bayer 4x4)!
    a.label("printer_dither_hook")
    # If called from SD Print / Playback (r9 == PRINTER_PLAYBACK_DITHER_CALL + 4, which skips printer_prep_hook)
    # and Print Menu -> Negative is ON, invert buf in-place before dithering!
    a.mov32(6, PRINTER_PLAYBACK_DITHER_CALL + 4)
    a.sfeq(9, 6)
    a.bnf("dith_after_pb_neg")
    a.mov32(6, CFG_ADDR_PRINT_NEG)
    a.lwz(7, 0, 6)
    a.mov32(8, "STR_PNEG_ON")
    a.sfeq(7, 8)
    a.bnf("dith_after_pb_neg")
    a.mul(6, 4, 5)
    a.ori(7, 3, 0)
    a.add(6, 3, 6)
    a.addi(15, 0, 255)
    a.label("dith_pb_neg_loop")
    a.sfltu(7, 6)
    a.bnf("dith_after_pb_neg")
    a.lbz(8, 0, 7)
    a.sub(8, 15, 8)
    a.sb(0, 7, 8)
    a.addi(7, 7, 1)
    a.j("dith_pb_neg_loop")
    a.label("dith_after_pb_neg")
    a.mov32(6, CFG_ADDR_GBC_PRINT)
    a.lwz(7, 0, 6)
    a.mov32(8, "STR_GBPRINT_STOCK")
    a.sfeq(7, 8)
    a.bf("dith_stock")
    a.mov32(8, "STR_GBPRINT_1BIT")
    a.sfeq(7, 8)
    a.bnf("dith_chk_auto")
    a.addi(12, 0, 1)                # r12 = 1 (1-Bit Crisp)
    a.j("dith_run")
    a.label("dith_chk_auto")
    a.mov32(8, "STR_GBPRINT_AUTO")
    a.sfeq(7, 8)
    a.bnf("dith_gbc_default")
    a.mov32(6, SYSCTRL_ADDR)
    a.lbz(7, 97, 6)
    a.sfeqi(7, 2)
    a.bnf("dith_stock")
    a.lbz(7, 101, 6)
    a.sfgeui(7, len(selected_filters))
    a.bf("dith_stock")
    a.mov32(8, "DITHER_FILTER_MASK")
    a.add(8, 8, 7)
    a.lbz(7, 0, 8)
    a.sfeqi(7, 0)
    a.bf("dith_stock")
    a.label("dith_gbc_default")
    a.addi(12, 0, 2)                # Default (GBC 1-Bit / GBC 4-Shade / Auto on GBC filter) -> Crisp 2x2 GBC Bayer 4x4!

    a.label("dith_run")
    # Determine Print Tone -> r13: 0=Normal, 28=Lighter, -28=Darker, 1000=High Contrast
    a.addi(13, 0, 0)
    a.mov32(6, CFG_ADDR_PRINT_TONE)
    a.lwz(7, 0, 6)
    a.mov32(8, "STR_PTONE_LIGHT")
    a.sfeq(7, 8)
    a.bnf("tone_chk_dark")
    a.addi(13, 0, 28)
    a.j("tone_ready")
    a.label("tone_chk_dark")
    a.mov32(8, "STR_PTONE_DARK")
    a.sfeq(7, 8)
    a.bnf("tone_chk_hi")
    a.addi(13, 0, -28)
    a.j("tone_ready")
    a.label("tone_chk_hi")
    a.mov32(8, "STR_PTONE_HICON")
    a.sfeq(7, 8)
    a.bnf("tone_ready")
    a.addi(13, 0, 1000)
    a.label("tone_ready")

    # Save callee-saved r14, r16, r18, r20 on a 16-byte stack frame for clean 2D (x, y) loop
    a.addi(1, 1, -16)
    a.sw(0, 1, 14)
    a.sw(4, 1, 16)
    a.sw(8, 1, 18)
    a.sw(12, 1, 20)

    a.ori(14, 3, 0)                 # r14 = ptr
    a.addi(16, 0, 0)                # r16 = y (0..h-1)
    a.mov32(18, SHARED_DATA_ADDR)   # r18 = BAYER 4x4 table (16 signed bytes -8..+7)
    a.addi(20, 0, 255)              # r20 = 255 (white paper)

    a.label("dith_y_loop")
    a.sfeq(16, 5)
    a.bf("dith_epilogue")
    a.addi(6, 0, 0)                 # r6 = x (0..w-1)
    a.srli(7, 16, 1)                # chunky 2x2 Game Boy pixel scale: by = (y >> 1) & 3
    a.andi(7, 7, 3)
    a.slli(7, 7, 2)                 # r7 = ((y >> 1) & 3) << 2

    a.label("dith_x_loop")
    a.sfeq(6, 4)
    a.bf("dith_y_next")
    a.lbz(8, 0, 14)                 # r8 = pixel Y (0..255)

    # Apply Print Tone (r13)
    a.sfeqi(13, 0)
    a.bf("dith_after_tone")
    a.sfeqi(13, 1000)
    a.bnf("dith_add_bias")
    # High Contrast: v = 128 + (v - 128) + ((v - 128) >> 1)
    a.addi(15, 8, -128)
    a.srai(17, 15, 1)
    a.add(8, 8, 17)
    a.j("dith_after_tone")
    a.label("dith_add_bias")
    a.add(8, 8, 13)
    a.label("dith_after_tone")

    # Pure solid black (<48) & pure solid white (>220) bypass Bayer so whites have ZERO speckles & borders stay pure black!
    a.sfltsi(8, 48)
    a.bf("dith_write_black")
    a.sfgtsi(8, 220)
    a.bnf("dith_chk_bayer")
    a.sb(0, 14, 20)                 # 255 (pure white paper)
    a.j("dith_x_next")

    # Apply Authentic Chunky 2x2-Scaled Game Boy Bayer 4x4 if r12 == 2
    a.label("dith_chk_bayer")
    a.sfeqi(12, 2)
    a.bnf("dith_thresh")
    a.srli(15, 6, 1)                # bx = (x >> 1) & 3
    a.andi(15, 15, 3)
    a.or_(15, 15, 7)                # (((y >> 1) & 3) << 2) | ((x >> 1) & 3)
    a.add(15, 18, 15)
    a.lbs(15, 0, 15)                # signed Bayer (-8..+7)
    a.slli(17, 15, 4)               # b * 16
    a.slli(15, 15, 1)               # b * 2
    a.sub(15, 17, 15)               # b * 14 (-112..+98 -> full 4-shade GBC Bayer sweep!)
    a.add(8, 8, 15)

    a.label("dith_thresh")
    a.sfltsi(8, 128)
    a.bf("dith_write_black")
    a.sb(0, 14, 20)                 # 255 (white)
    a.j("dith_x_next")
    a.label("dith_write_black")
    a.sb(0, 14, 0)                  # 0 (black dot)
    a.label("dith_x_next")
    a.addi(14, 14, 1)
    a.addi(6, 6, 1)
    a.j("dith_x_loop")

    a.label("dith_y_next")
    a.addi(16, 16, 1)
    a.j("dith_y_loop")

    a.label("dith_epilogue")
    a.lwz(14, 0, 1)
    a.lwz(16, 4, 1)
    a.lwz(18, 8, 1)
    a.lwz(20, 12, 1)
    a.addi(1, 1, 16)
    a.addi(11, 0, 1)
    a.jr(9)
    a.label("dith_stock")
    a.j(PRINTER_DITHER_FUNC)

    # --- 2c. Replace Digital Zoom (Hold UP / Hold DOWN) with Border Overlay Cycling (OFF / #1..#17) ---
    # Works independently on top of ANY custom filter (e.g. Game Boy Camera filter + GBC Border!).
    # Uses SysCtrl[102] as 0=OFF, 1..17=border index 0..16 in BORDER_RES_TABLE_ADDR (0x02079700).
    a.label("apply_border_overlay")
    # r3 = cur (0=OFF, 1..17=border)
    # Wait for CSI/MJPEG idle just like stock 0x02009B70..0x02009B7C so hardware JPEG decode always succeeds!
    a.addi(1, 1, -12)
    a.sw(0, 1, 9)
    a.sw(4, 1, 14)
    a.ori(14, 3, 0)
    a.jal(CSI_PAUSE_FUNC)
    a.label("border_wait_csi")
    a.jal(CSI_BUSY_FUNC)
    a.sfeqi(11, 1)
    a.bf("border_wait_csi")
    a.sfeqi(14, 0)
    a.bnf("border_enable")
    # Turn border OFF (never touch user's CFG_ADDR_ASPECT Proportions setting!)
    a.addi(3, 0, 8)
    a.addi(4, 0, 0)
    a.jal(BORDER_EN2_FUNC)
    a.addi(3, 0, 0)
    a.jal(BORDER_EN1_FUNC)
    a.jal(BORDER_CLEAR_FUNC)
    a.j("border_apply_ret")
    a.label("border_enable")
    a.addi(3, 0, 1)
    a.jal(BORDER_EN1_FUNC)
    a.addi(3, 0, 8)
    a.addi(4, 0, 1)
    a.jal(BORDER_EN2_FUNC)
    a.addi(3, 14, -1)               # idx = cur - 1 (0..20)
    a.slli(3, 3, 2)                 # idx * 4
    a.mov32(4, "CUSTOM_BORDER_RES_TABLE")
    a.add(3, 4, 3)
    a.lwz(3, 0, 3)                  # res_id = CUSTOM_BORDER_RES_TABLE[idx]
    a.jal(BORDER_LOAD_FUNC)
    a.label("border_apply_ret")
    a.lwz(9, 0, 1)
    a.lwz(14, 4, 1)
    a.addi(1, 1, 12)
    a.jr(9)

    # Short-press DOWN: cycles ONLY Normal (SysCtrl[97]=0) <-> Custom Filters (0..N-1), never touching borders!
    a.label("filter_short_down")
    a.lbz(3, 97, 2)
    a.sfeqi(3, 2)
    a.bf("fsd_in_filters")
    a.addi(3, 0, 2)
    a.sb(97, 2, 3)
    a.sb(101, 2, 0)                 # filter 0
    a.j(PHOTO_SHORT_DOWN_DONE)
    a.label("fsd_in_filters")
    a.lbz(3, 101, 2)
    a.sfgeui(3, len(selected_filters) - 1)
    a.bf("fsd_to_normal")
    a.addi(3, 3, 1)
    a.sb(101, 2, 3)
    a.j(PHOTO_SHORT_DOWN_DONE)
    a.label("fsd_to_normal")
    a.sb(97, 2, 0)                  # Normal (no filter)
    a.j(PHOTO_SHORT_DOWN_DONE)

    # Short-press UP: cycles ONLY Normal (SysCtrl[97]=0) <-> Custom Filters (N-1..0), never touching borders!
    a.label("filter_short_up")
    a.lbz(3, 97, 2)
    a.sfeqi(3, 2)
    a.bf("fsu_in_filters")
    a.addi(3, 0, 2)
    a.sb(97, 2, 3)
    a.addi(3, 0, len(selected_filters) - 1)
    a.sb(101, 2, 3)
    a.j(PHOTO_SHORT_UP_DONE)
    a.label("fsu_in_filters")
    a.lbz(3, 101, 2)
    a.sfeqi(3, 0)
    a.bf("fsu_to_normal")
    a.addi(3, 3, -1)
    a.sb(101, 2, 3)
    a.j(PHOTO_SHORT_UP_DONE)
    a.label("fsu_to_normal")
    a.sb(97, 2, 0)                  # Normal (no filter)
    a.j(PHOTO_SHORT_UP_DONE)

    a.label("border_hold_down")
    # Entry: r2 = SysCtrl (0x02084600); returns via PHOTO_HOLD_DOWN_DONE_ADDR (0x02009E04)
    a.addi(3, 0, 1)
    a.sb(117, 2, 3)                 # suppress short-press on key release
    a.lbz(3, 102, 2)                # cur (0..21)
    a.sfeqi(3, 0)
    a.bnf("bhd_dec")
    a.addi(3, 0, len(GB_BORDER_RES_IDS))
    a.j("bhd_store")
    a.label("bhd_dec")
    a.addi(3, 3, -1)
    a.label("bhd_store")
    a.sb(102, 2, 3)
    a.jal("apply_border_overlay")
    a.j(PHOTO_HOLD_DOWN_DONE_ADDR)

    a.label("border_hold_up")
    # Entry: r2 = SysCtrl (0x02084600); returns via PHOTO_HOLD_UP_DONE_ADDR (0x0200A0E0)
    a.addi(3, 0, 1)
    a.sb(117, 2, 3)                 # suppress short-press on key release
    a.lbz(3, 102, 2)                # cur (0..21)
    a.sfgeui(3, len(GB_BORDER_RES_IDS))
    a.bnf("bhu_inc")
    a.addi(3, 0, 0)
    a.j("bhu_store")
    a.label("bhu_inc")
    a.addi(3, 3, 1)
    a.label("bhu_store")
    a.sb(102, 2, 3)
    a.jal("apply_border_overlay")
    a.j(PHOTO_HOLD_UP_DONE_ADDR)

    # --- 2d. Auto-Delete DestBin.bin from SD Card After Successful Firmware Update ---
    a.label("destbin_cleanup_and_poweroff")
    a.sfeqi(18, 0)                  # r18 == 0 means update verified & succeeded!
    a.bnf("destbin_skip_del")
    a.addi(1, 1, -8)
    a.sw(0, 1, 9)
    a.mov32(3, DESTBIN_STR_ADDR)    # "DestBin.bin"
    a.jal(FATFS_UNLINK_FUNC)        # f_unlink("DestBin.bin")
    a.lwz(9, 0, 1)
    a.addi(1, 1, 8)
    a.label("destbin_skip_del")
    a.j(POWEROFF_HELPER_FUNC)

    # --- 2e. Reload Active Game Boy Border After Printing (fixes glitched border after print!) ---
    a.label("printer_post_reload_border")
    a.addi(1, 1, -8)
    a.sw(0, 1, 9)
    a.jal(PRINTER_POST_ORIG_FUNC)   # original call 0x02003EE4(0)
    a.mov32(6, SYSCTRL_ADDR)
    a.lbz(3, 102, 6)                # SysCtrl[102] = active border (0=OFF, 1..17=ON)
    a.sfeqi(3, 0)
    a.bf("post_print_ret")
    a.jal("apply_border_overlay")   # cleanly re-decode border into RAM so it never glitches!
    a.label("post_print_ret")
    a.lwz(9, 0, 1)
    a.addi(1, 1, 8)
    a.jr(9)

    # --- 2f. Hold Printer Button in Camera Mode OR SD Print Mode -> Opens Dedicated Print Menu! ---
    a.label("print_btn_dispatch")
    a.sfeqi(2, 0)
    a.bf(PHOTO_PRINT_BTN_SHORT)
    a.sfeqi(2, 1)
    a.bnf(PHOTO_PRINT_BTN_EXIT)
    a.addi(1, 1, -12)
    a.mov32(3, "PRINT_MENU")
    a.sw(0, 1, 3)
    a.mov32(3, MENU_ITEM_WINDOW_ADDR)
    a.addi(4, 0, 1)
    a.jal(UI_OPEN_WINDOW_FUNC)
    a.addi(1, 1, 12)
    a.j(PHOTO_PRINT_BTN_EXIT)

    # SD Print (Playback Mode) Printer button (msg 0x21 @ 0x0200BBA8, r14 = 0 short / 1 hold!)
    a.label("pb_print_btn_dispatch")
    a.sfeqi(14, 0)
    a.bf(PLAYBACK_PRINT_BTN_SHORT)
    a.sfeqi(14, 1)
    a.bnf(PLAYBACK_PRINT_BTN_EXIT)
    a.addi(1, 1, -12)
    a.mov32(3, "PRINT_MENU")
    a.sw(0, 1, 3)
    a.mov32(3, MENU_ITEM_WINDOW_ADDR)
    a.addi(4, 0, 1)
    a.jal(UI_OPEN_WINDOW_FUNC)
    a.addi(1, 1, 12)
    a.j(PLAYBACK_PRINT_BTN_EXIT)

    # --- 2g. Main-Thread Border Sync Helper + 1s Tick (0x020796F0 -> photo_ui_border_sync_tick) ---
    # Runs safely in the MAIN UI THREAD (never inside CSI interrupt!) so SPI Flash + MJPEG border decode
    # ALWAYS succeeds when you pick GBC #01..#21 or Off in the Print Menu (Hold Printer button)!
    a.label("sync_border_now")
    a.mov32(8, CFG_ADDR_BORDER)
    a.lwz(12, 0, 8)
    a.mov32(8, CFG_ADDR_BORDER_PREV)
    a.lwz(13, 0, 8)
    a.sfeq(12, 13)
    a.bf("sbn_ret")
    a.addi(1, 1, -24)
    a.sw(0, 1, 9); a.sw(4, 1, 3); a.sw(8, 1, 4); a.sw(12, 1, 5); a.sw(16, 1, 14)
    a.sw(0, 8, 12)                  # CFG_ADDR_BORDER_PREV = new val
    a.mov32(14, "OPT_BORDER")
    a.addi(3, 0, 0)                 # idx = 0..21
    a.label("bsync_loop")
    a.sfgeui(3, len(GB_BORDER_RES_IDS) + 1)
    a.bf("bsync_done")
    a.lwz(13, 4, 14)                # opt[idx].str
    a.sfeq(12, 13)
    a.bf("bsync_found")
    a.addi(14, 14, 8)
    a.addi(3, 3, 1)
    a.j("bsync_loop")
    a.label("bsync_found")
    a.mov32(8, SYSCTRL_ADDR)
    a.sb(102, 8, 3)                 # SysCtrl[102] = 0..21
    a.jal("apply_border_overlay")
    a.label("bsync_done")
    a.lwz(9, 0, 1); a.lwz(3, 4, 1); a.lwz(4, 8, 1); a.lwz(5, 12, 1); a.lwz(14, 16, 1)
    a.addi(1, 1, 24)
    a.label("sbn_ret")
    a.jr(9)

    a.label("photo_ui_border_sync_tick")
    a.addi(1, 1, -8)
    a.sw(0, 1, 9)
    a.jal("sync_border_now")
    a.lwz(9, 0, 1)
    a.addi(1, 1, 8)
    a.j(PHOTO_500MS_ORIG_FUNC)

    # --- 2g2. Photo Open Hook (0x02079678): First-boot defaults (Date OFF, Sound OFF, Game Boy Pocket filter!) ---
    # Also resets CFG_ADDR_BORDER_PREV = 0 so active GBC Border ALWAYS re-applies cleanly when entering Camera Mode!
    default_filter_idx = next((i for i, f in enumerate(selected_filters) if f["id"] == "gbpocket"), 0)
    a.label("photo_open_hook")
    a.mov32(6, CFG_ADDR_BORDER_PREV)
    a.sw(0, 6, 0)                   # force border re-sync on entering Camera Mode (fixes Border #01!)
    a.mov32(6, CFG_ADDR_BOOT_INIT)
    a.lwz(7, 0, 6)
    a.sfeqi(7, 0x5A)
    a.bf("poh_tail")
    a.addi(7, 0, 0x5A)
    a.sw(0, 6, 7)
    # Disable Date Stamp & Key Sound by default, and lock Photo Resolution to native sensor (no fake 20MP!)
    a.mov32(7, STOCK_STR_OFF)
    a.mov32(6, CFG_ADDR_TIMESTAMP)
    a.sw(0, 6, 7)
    a.mov32(6, CFG_ADDR_KEYSOUND)
    a.sw(0, 6, 7)
    a.mov32(7, STOCK_STR_NATIVE_RES)
    a.mov32(6, CFG_ADDR_PHOTO_RES)
    a.sw(0, 6, 7)
    # Default camera filter = Game Boy Pocket!
    a.mov32(6, SYSCTRL_ADDR)
    a.addi(7, 0, 2)
    a.sb(97, 6, 7)
    a.addi(7, 0, default_filter_idx)
    a.sb(101, 6, 7)
    a.label("poh_tail")
    a.j(PHOTO_OPEN_ORIG_FUNC)

    # --- 2g3. Print Menu & USB Mode Menu Back/Menu Button Hooks ---
    # Entry: r3 = window handle; checks *(uint32*)0x02081330 == &PRINT_MENU or &USB_MODE_MENU
    a.label("print_menu_back_hook")
    a.mov32(6, MENU_ITEM_CUR_PTR_ADDR)
    a.lwz(7, 0, 6)
    a.mov32(8, "PRINT_MENU")
    a.sfeq(7, 8)
    a.bf("pmb_close_print")
    a.mov32(8, "USB_MODE_MENU")
    a.sfeq(7, 8)
    a.bnf("pmb_stock")
    # Closing USB Mode Select popup: destroy popup, and if mode changed, cleanly detach USB (500ms) & restart TASK_USB_DEVICE (9)!
    a.addi(1, 1, -8)
    a.sw(0, 1, 3)
    a.ori(3, 1, 0)
    a.jal(WIN_DESTROY_FUNC)
    a.addi(1, 1, 8)
    a.mov32(6, CFG_ADDR_USB_MODE)
    a.lwz(7, 0, 6)
    a.mov32(6, CFG_ADDR_USB_PREV)
    a.lwz(8, 0, 6)
    a.sfeq(7, 8)
    a.bf(MENU_ITEM_BACK_DONE)
    a.sw(0, 6, 7)
    a.mov32(6, CFG_ADDR_USB_PROMPT)
    a.addi(7, 0, 2)                 # 2 = switching mode (suppress re-popup & USBPRINT check during restart!)
    a.sw(0, 6, 7)
    a.jal(USB_DEV_CLOSE_FUNC)       # cleanly close old USB mode (frees buffers & drops USB D+!)
    a.addi(3, 0, 500)
    a.jal(DELAY_MS_ADDR)            # 500ms detach pause for clean Windows PnP re-enumeration!
    a.addi(3, 0, 0)
    a.jal(USB_DEV_OPEN_FUNC)        # directly re-open USB in new mode (Webcam / USB Print / Data Transfer)!
    a.j(MENU_ITEM_BACK_DONE)
    a.label("pmb_close_print")
    a.addi(1, 1, -8)
    a.sw(0, 1, 3)                   # &handle on stack
    a.ori(3, 1, 0)
    a.jal(WIN_DESTROY_FUNC)         # close popup Print Menu -> return straight to Camera / SD Print!
    a.addi(1, 1, 8)
    a.jal("sync_border_now")        # apply selected GBC Border INSTANTLY on live preview!
    a.j(MENU_ITEM_BACK_DONE)
    a.label("pmb_stock")
    a.addi(3, 0, 6)
    a.jal(TASK_START_FUNC)
    a.j(MENU_ITEM_BACK_CONT)

    a.label("print_menu_menu_hook")
    a.mov32(6, MENU_ITEM_CUR_PTR_ADDR)
    a.lwz(7, 0, 6)
    a.mov32(8, "PRINT_MENU")
    a.sfeq(7, 8)
    a.bf("pmm_close_print")
    a.mov32(8, "USB_MODE_MENU")
    a.sfeq(7, 8)
    a.bnf("pmm_stock")
    a.addi(1, 1, -8)
    a.sw(0, 1, 3)
    a.ori(3, 1, 0)
    a.jal(WIN_DESTROY_FUNC)
    a.addi(1, 1, 8)
    a.mov32(6, CFG_ADDR_USB_MODE)
    a.lwz(7, 0, 6)
    a.mov32(6, CFG_ADDR_USB_PREV)
    a.lwz(8, 0, 6)
    a.sfeq(7, 8)
    a.bf(MENU_ITEM_MENU_DONE)
    a.sw(0, 6, 7)
    a.mov32(6, CFG_ADDR_USB_PROMPT)
    a.addi(7, 0, 2)
    a.sw(0, 6, 7)
    a.jal(USB_DEV_CLOSE_FUNC)
    a.addi(3, 0, 500)
    a.jal(DELAY_MS_ADDR)
    a.addi(3, 0, 0)
    a.jal(USB_DEV_OPEN_FUNC)
    a.j(MENU_ITEM_MENU_DONE)
    a.label("pmm_close_print")
    a.addi(1, 1, -8)
    a.sw(0, 1, 3)
    a.ori(3, 1, 0)
    a.jal(WIN_DESTROY_FUNC)
    a.addi(1, 1, 8)
    a.jal("sync_border_now")
    a.j(MENU_ITEM_MENU_DONE)
    a.label("pmm_stock")
    a.addi(3, 0, 6)
    a.jal(TASK_START_FUNC)
    a.j(MENU_ITEM_MENU_CONT)

    # --- 2g5. USB Mode Select (USB Print / Data Transfer / Webcam Mode + Live Webcam Filters!) ---
    # Override r2 in taskUsbDeviceOpen (0x0200D8A0): if CFG_ADDR_USB_MODE == STR_USB_WEBCAM -> force r2 = 1 (UVC Webcam)!
    a.label("usb_mode_override_hook")
    a.mov32(6, CFG_ADDR_USB_MODE)
    a.lwz(7, 0, 6)
    a.mov32(8, "STR_USB_WEBCAM")
    a.sfeq(7, 8)
    a.bnf("umo_keep")
    a.addi(2, 0, 1)                 # Force UVC Webcam Mode (even with SD card inserted!)
    a.label("umo_keep")
    # Re-execute original instruction at 0x0200D8A0 (if r3 != 2 -> 0x0200D8C4, else 0x0200D8A4)
    a.sfnei(3, 2)
    a.bf(0x0200D8C4)
    a.j(0x0200D8A4)

    # Post-open USB hook (replaces jal 0x0200628C at 0x0200D920):
    # Purely registers CUSTOM_USB_MSG_TABLE (stock 0x01/0x02/0x0A/0x26 + UP/DOWN live Webcam filters + MENU mode toggle).
    # NEVER opens a modal uiOpenWindow here so usb_dev_service (0x0203F784) responds immediately to PC/Phone PnP!
    a.label("usb_open_post_hook")
    a.mov32(3, "CUSTOM_USB_MSG_TABLE")
    a.j(MSG_DEAL_REG_FUNC)

    # USB Device msg handlers: UP (0x1E) & DOWN (0x1F) cycle live filters in Webcam Mode; MENU (0x22) opens USB Mode Select!
    a.label("usb_msg_filter_down")
    a.sfeqi(4, 1)
    a.bnf("um_ret0")
    a.lwz(3, 0, 5)
    a.sfeqi(3, 0)
    a.bnf("um_ret0")
    a.mov32(6, SYSCTRL_ADDR)
    a.lbz(3, 97, 6)
    a.sfeqi(3, 2)
    a.bf("umd_in")
    a.addi(3, 0, 2)
    a.sb(97, 6, 3)
    a.sb(101, 6, 0)
    a.j("um_ret0")
    a.label("umd_in")
    a.lbz(3, 101, 6)
    a.sfgeui(3, len(selected_filters) - 1)
    a.bf("umd_norm")
    a.addi(3, 3, 1)
    a.sb(101, 6, 3)
    a.j("um_ret0")
    a.label("umd_norm")
    a.sb(97, 6, 0)
    a.j("um_ret0")

    a.label("usb_msg_filter_up")
    a.sfeqi(4, 1)
    a.bnf("um_ret0")
    a.lwz(3, 0, 5)
    a.sfeqi(3, 0)
    a.bnf("um_ret0")
    a.mov32(6, SYSCTRL_ADDR)
    a.lbz(3, 97, 6)
    a.sfeqi(3, 2)
    a.bf("umu_in")
    a.addi(3, 0, 2)
    a.sb(97, 6, 3)
    a.addi(3, 0, len(selected_filters) - 1)
    a.sb(101, 6, 3)
    a.j("um_ret0")
    a.label("umu_in")
    a.lbz(3, 101, 6)
    a.sfeqi(3, 0)
    a.bf("umu_norm")
    a.addi(3, 3, -1)
    a.sb(101, 6, 3)
    a.j("um_ret0")
    a.label("umu_norm")
    a.sb(97, 6, 0)
    a.j("um_ret0")

    # MENU button while plugged into USB: directly toggle Mass Storage (USB Print) <-> Webcam Mode (zero modal popup!)
    a.label("usb_msg_open_menu")
    a.sfeqi(4, 1)
    a.bnf("um_ret0")
    a.lwz(3, 0, 5)
    a.sfeqi(3, 0)
    a.bnf("um_ret0")
    a.addi(1, 1, -8)
    a.sw(0, 1, 9)
    a.mov32(6, CFG_ADDR_USB_MODE)
    a.lwz(7, 0, 6)
    a.mov32(8, "STR_USB_WEBCAM")
    a.sfeq(7, 8)
    a.bf("um_to_msc")
    a.sw(0, 6, 8)                   # switch -> Webcam Mode
    a.j("um_reinit")
    a.label("um_to_msc")
    a.mov32(8, "STR_USB_PRINT")
    a.sw(0, 6, 8)                   # switch -> USB Print / Mass Storage
    a.label("um_reinit")
    a.mov32(6, CFG_ADDR_USB_PROMPT)
    a.addi(7, 0, 2)                 # mark mode-switch so usb_direct_print_hook skips USBPRINT check
    a.sw(0, 6, 7)
    a.jal(USB_DEV_CLOSE_FUNC)       # drop USB D+ cleanly
    a.addi(3, 0, 500)
    a.jal(DELAY_MS_ADDR)            # 500ms clean PnP detach
    a.addi(3, 0, 0)
    a.jal(USB_DEV_OPEN_FUNC)        # re-enumerate in new USB mode!
    a.mov32(6, CFG_ADDR_USB_PROMPT)
    a.sw(0, 6, 0)
    a.lwz(9, 0, 1)
    a.addi(1, 1, 8)
    a.label("um_ret0")
    a.addi(11, 0, 0)
    a.jr(9)

    # --- 2g4. Video Mode UP/DOWN Custom Filter Cycling (0x0200F6A0 & 0x0200F88C) ---
    a.label("video_filter_down")
    a.sfeqi(2, 0)                   # key press event only
    a.bnf("vfd_exit")
    a.mov32(6, SYSCTRL_ADDR)
    a.lbz(3, 97, 6)
    a.sfeqi(3, 2)
    a.bf("vfd_in")
    a.addi(3, 0, 2)
    a.sb(97, 6, 3)
    a.sb(101, 6, 0)
    a.j("vfd_exit")
    a.label("vfd_in")
    a.lbz(3, 101, 6)
    a.sfgeui(3, len(selected_filters) - 1)
    a.bf("vfd_norm")
    a.addi(3, 3, 1)
    a.sb(101, 6, 3)
    a.j("vfd_exit")
    a.label("vfd_norm")
    a.sb(97, 6, 0)
    a.label("vfd_exit")
    a.j(VIDEO_DOWN_EXIT_ADDR)

    a.label("video_filter_up")
    a.sfeqi(2, 0)                   # key press event only
    a.bnf("vfu_exit")
    a.mov32(6, SYSCTRL_ADDR)
    a.lbz(3, 97, 6)
    a.sfeqi(3, 2)
    a.bf("vfu_in")
    a.addi(3, 0, 2)
    a.sb(97, 6, 3)
    a.addi(3, 0, len(selected_filters) - 1)
    a.sb(101, 6, 3)
    a.j("vfu_exit")
    a.label("vfu_in")
    a.lbz(3, 101, 6)
    a.sfeqi(3, 0)
    a.bf("vfu_norm")
    a.addi(3, 3, -1)
    a.sb(101, 6, 3)
    a.j("vfu_exit")
    a.label("vfu_norm")
    a.sb(97, 6, 0)
    a.label("vfu_exit")
    a.j(VIDEO_UP_EXIT_ADDR)

    # --- 2h. USB Direct Print Hook (inside taskUsbDeviceClose @ 0x0200D844) ---
    # Resets CFG_ADDR_USB_PROMPT = 0 so USB Mode Select appears next plug-in, and
    # when in USB Print mode (not Data Transfer), immediately prints USBPRINT.JPG & deletes it!
    a.label("usb_direct_print_hook")
    a.addi(1, 1, -16)
    a.sw(0, 1, 9)
    a.sw(4, 1, 14)
    a.sw(8, 1, 16)
    a.jal(SD_REMOUNT_FUNC)          # original call: remount FatFs SD card (r3=1)
    # If CFG_ADDR_USB_PROMPT == 2, we are restarting USB to switch modes -> skip prompt reset & USBPRINT!
    a.mov32(6, CFG_ADDR_USB_PROMPT)
    a.lwz(7, 0, 6)
    a.sfeqi(7, 2)
    a.bf("udp_done")
    a.sw(0, 6, 0)                   # real USB unplug -> reset prompt for next plug-in
    # Skip auto-print if user explicitly chose Data Transfer mode
    a.mov32(6, CFG_ADDR_USB_MODE)
    a.lwz(7, 0, 6)
    a.mov32(8, "STR_USB_DATA")
    a.sfeq(7, 8)
    a.bf("udp_done")
    a.mov32(3, "STR_USBPRINT_FILE") # "USBPRINT.JPG"
    a.addi(4, 0, 1)                 # FA_READ
    a.jal(FS_OPEN_FUNC)
    a.sfltsi(11, 0)                 # fd < 0 -> no USBPRINT.JPG queued
    a.bf("udp_done")
    a.ori(14, 11, 0)                # r14 = fd
    a.mov32(16, SYSCTRL_ADDR)
    a.ori(3, 14, 0)                 # fd
    a.lbz(4, 124, 16)               # SysCtrl[124] = print density
    a.lbz(5, 123, 16)               # SysCtrl[123] = print mode
    a.lbz(6, 1, 16)                 # SysCtrl[1]
    a.jal(PRINTER_PLAYBACK_FUNC)    # PRINT IMMEDIATELY!
    a.ori(3, 14, 0)
    a.jal(FS_CLOSE_FUNC)            # close(fd)
    a.mov32(3, "STR_USBPRINT_FILE")
    a.jal(FATFS_UNLINK_FUNC)        # delete USBPRINT.JPG so it never prints twice!
    a.label("udp_done")
    a.lwz(9, 0, 1)
    a.lwz(14, 4, 1)
    a.lwz(16, 8, 1)
    a.addi(1, 1, 16)
    a.jr(9)

    # --- 3. Dithered-filter lookup table (1 = Bayer-dithered filter like GBC/GBP/GBColor/PS1/Mac1Bit) ---
    a.align(4)
    a.label("DITHER_FILTER_MASK")
    mask_bytes = bytes(1 if (f.get("flags", 0) & 0x01) else 0 for f in selected_filters)
    a.emit_bytes(mask_bytes)
    a.align(4)

    # 21-border resource ID table (1..17 + bonus in-place slots 20, 25, 38, 39)
    a.label("CUSTOM_BORDER_RES_TABLE")
    for _rid in GB_BORDER_RES_IDS:
        a.emit_bytes(struct.pack("<I", _rid))
    a.align(4)

    # --- 4. Relocated 19-Item Settings Menu (15 stock + 4 custom GBC/Printer items) ---
    def emit_str(lbl: str, text: str):
        a.label(lbl)
        a.emit_bytes(text.encode("ascii") + b"\x00")
        a.align(4)

    emit_str("STR_LBL_GBPRINT", "Print Style")
    emit_str("STR_GBPRINT_AUTO", "1:1 Screen")
    emit_str("STR_GBPRINT_4SHADE", "GBC 4-Shade")
    emit_str("STR_GBPRINT_BAYER", "GBC 1-Bit")
    emit_str("STR_GBPRINT_1BIT", "1-Bit Crisp")
    emit_str("STR_GBPRINT_STOCK", "Stock Dither")

    emit_str("STR_LBL_PX", "Pixel Size")
    emit_str("STR_PX_3", "3x True GBC")
    emit_str("STR_PX_2", "2x Retro")
    emit_str("STR_PX_4", "4x Chunky")
    emit_str("STR_PX_1", "1x Fine")

    emit_str("STR_LBL_PMODE", "Print Mode")
    emit_str("STR_LBL_PDENS", "Print Density")
    emit_str("STR_LBL_PNEG", "Negative")
    emit_str("STR_PNEG_OFF", "Off")
    emit_str("STR_PNEG_ON", "On")
    emit_str("STR_USBPRINT_FILE", "USBPRINT.JPG")

    emit_str("STR_LBL_BORDER", "GBC Border")
    border_lbls = ["STR_BRD_0"]
    emit_str("STR_BRD_0", "Off")
    for _bi in range(1, len(GB_BORDER_RES_IDS) + 1):
        _bl = f"STR_BRD_{_bi}"
        emit_str(_bl, f"GBC #{_bi:02d}")
        border_lbls.append(_bl)

    emit_str("STR_LBL_PTONE", "Print Tone")
    emit_str("STR_PTONE_NORM", "Normal")
    emit_str("STR_PTONE_LIGHT", "Lighter")
    emit_str("STR_PTONE_DARK", "Darker")
    emit_str("STR_PTONE_HICON", "High Contrast")

    emit_str("STR_LBL_PRATIO", "Print Ratio")
    emit_str("STR_PRATIO_AUTO", "Auto Fit")
    emit_str("STR_PRATIO_GBC", "GBC 10:9")
    emit_str("STR_PRATIO_SQ", "1:1 Square")
    emit_str("STR_PRATIO_43", "4:3 Photo")
    emit_str("STR_PRATIO_FULL", "Full 16:9")

    emit_str("STR_LBL_DITHER", "Filter Dither")
    emit_str("STR_D_MED", "Medium")
    emit_str("STR_D_HI", "Strong")
    emit_str("STR_D_SOFT", "Soft")
    emit_str("STR_D_OFF", "Off")

    emit_str("STR_LBL_ASPECT", "Proportions")
    emit_str("STR_ORIG", "Original")
    emit_str("STR_16_9", "16:9")
    emit_str("STR_4_3", "4:3")
    emit_str("STR_3_2", "3:2")
    emit_str("STR_SQ", "1:1 GBC")

    emit_str("STR_LBL_UV", "UV Swap")
    emit_str("STR_UV_NORM", "Default")
    emit_str("STR_UV_SWAP", "Swapped")

    emit_str("STR_LBL_USBMODE", "USB Mode")
    emit_str("STR_USB_PRINT", "USB Print")
    emit_str("STR_USB_DATA", "Data Transfer")
    emit_str("STR_USB_WEBCAM", "Webcam Mode")

    # Option arrays (8 bytes each: uint32 image=0, uint32 str_ptr)
    def emit_opts(lbl: str, str_labels: list):
        a.align(4)
        a.label(lbl)
        for sl in str_labels:
            a.emit_bytes(struct.pack("<II", 0, a.labels[sl]))

    emit_opts("OPT_GBPRINT", ["STR_GBPRINT_BAYER", "STR_GBPRINT_4SHADE", "STR_GBPRINT_AUTO", "STR_GBPRINT_1BIT", "STR_GBPRINT_STOCK"])
    emit_opts("OPT_BORDER", border_lbls)
    emit_opts("OPT_PX", ["STR_PX_3", "STR_PX_2", "STR_PX_4", "STR_PX_1"])
    emit_opts("OPT_PTONE", ["STR_PTONE_NORM", "STR_PTONE_LIGHT", "STR_PTONE_DARK", "STR_PTONE_HICON"])
    emit_opts("OPT_PNEG", ["STR_PNEG_OFF", "STR_PNEG_ON"])
    emit_opts("OPT_PRATIO", ["STR_PRATIO_GBC", "STR_PRATIO_SQ", "STR_PRATIO_AUTO", "STR_PRATIO_43", "STR_PRATIO_FULL"])
    emit_opts("OPT_DITHER", ["STR_D_MED", "STR_D_HI", "STR_D_SOFT", "STR_D_OFF"])
    emit_opts("OPT_ASPECT", ["STR_ORIG", "STR_16_9", "STR_4_3", "STR_3_2", "STR_SQ"])
    emit_opts("OPT_UV", ["STR_UV_NORM", "STR_UV_SWAP"])
    emit_opts("OPT_USBMODE", ["STR_USB_PRINT", "STR_USB_DATA", "STR_USB_WEBCAM"])

    # Dedicated Popup USB MODE SELECT MENU (opens automatically on USB plug-in, or press MENU while plugged in!)
    a.align(4)
    a.label("USB_MODE_ITEMS")
    a.emit_bytes(struct.pack("<5I", CFG_ID_USB_MODE, 0x80000004, a.labels["STR_LBL_USBMODE"], 3, a.labels["OPT_USBMODE"]))
    a.align(4)
    a.label("USB_MODE_PAGE")
    a.emit_bytes(struct.pack("<5I", 0, 0, 0x81000042, 1, a.labels["USB_MODE_ITEMS"]))
    a.align(4)
    a.label("USB_MODE_MENU")
    a.emit_bytes(struct.pack("<3I", 0, 1, a.labels["USB_MODE_PAGE"]))

    # Custom USB Device message table (stock 0x01/0x02/0x0A/0x26 + UP/DOWN live Webcam filters + MENU USB mode switch!)
    a.align(4)
    a.label("CUSTOM_USB_MSG_TABLE")
    for _mid, _fn in [
        (0x01, USB_MSG_01_ORIG),
        (0x02, USB_MSG_02_ORIG),
        (0x0A, USB_MSG_0A_ORIG),
        (0x26, USB_MSG_26_ORIG),
        (0x1E, a.labels["usb_msg_filter_up"]),
        (0x1F, a.labels["usb_msg_filter_down"]),
        (0x22, a.labels["usb_msg_open_menu"]),
        (0x2C, 0),
    ]:
        a.emit_bytes(struct.pack("<II", _mid, _fn))

    # Dedicated Popup PRINT MENU (opened by HOLDING the Printer button in Camera Mode or SD Print Mode!)
    a.align(4)
    a.label("PRINT_MENU_ITEMS")
    for cfg_id, img_id, lbl_s, n_opt, opt_ptr in [
        (CFG_ID_BORDER,      0x80000005, "STR_LBL_BORDER", len(border_lbls), a.labels["OPT_BORDER"]),
        (CFG_ID_GBC_PRINT,   0x8000000C, "STR_LBL_GBPRINT", 5, a.labels["OPT_GBPRINT"]),
        (CFG_ID_PIXEL_SIZE,  0x80000008, "STR_LBL_PX",      4, a.labels["OPT_PX"]),
        (CFG_ID_PRINT_RATIO, 0x80000005, "STR_LBL_PRATIO",  5, a.labels["OPT_PRATIO"]),
        (CFG_ID_PRINT_TONE,  0x80000008, "STR_LBL_PTONE",   4, a.labels["OPT_PTONE"]),
        (CFG_ID_PRINT_NEG,   0x80000008, "STR_LBL_PNEG",    2, a.labels["OPT_PNEG"]),
        (38,                 0x8000000C, "STR_LBL_PMODE",   2, STOCK_OPT_PRINT_MODE),
        (37,                 0x80000008, "STR_LBL_PDENS",   3, STOCK_OPT_PRINT_DENS),
    ]:
        a.emit_bytes(struct.pack("<5I", cfg_id, img_id, a.labels[lbl_s], n_opt, opt_ptr))

    a.align(4)
    a.label("PRINT_MENU_PAGE")
    a.emit_bytes(struct.pack("<5I", 0, 0, 0x81000042, 8, a.labels["PRINT_MENU_ITEMS"]))

    a.align(4)
    a.label("PRINT_MENU")
    a.emit_bytes(struct.pack("<3I", 0, 1, a.labels["PRINT_MENU_PAGE"]))

    # 21 menuItem entries in main SETUP menu (14 stock — Photo Resolution cfg=26 removed! — + 7 custom)
    a.align(4)
    a.label("MENU_ITEMS")
    orig_foff = (SETTINGS_ORIG_ITEMS_ADDR - BASE_SDRAM) + FLASH_SDRAM_BASE
    kept_stock = 0
    for _si in range(SETTINGS_ORIG_ITEM_COUNT):
        _entry = bytes(raw[orig_foff + _si * 20 : orig_foff + (_si + 1) * 20])
        _cid = struct.unpack_from("<I", _entry, 0)[0]
        if _cid == 26:  # Remove fake 20MP Photo Resolution menu item (locked to native sensor!)
            continue
        a.emit_bytes(_entry)
        kept_stock += 1

    # Append 8 custom items (including USB Mode!)
    for cfg_id, img_id, lbl_s, n_opt, opt_lbl in [
        (CFG_ID_USB_MODE,    0x80000004, "STR_LBL_USBMODE", 3, "OPT_USBMODE"),
        (CFG_ID_GBC_PRINT,   0x8000000C, "STR_LBL_GBPRINT", 5, "OPT_GBPRINT"),
        (CFG_ID_PIXEL_SIZE,  0x80000008, "STR_LBL_PX",      4, "OPT_PX"),
        (CFG_ID_PRINT_RATIO, 0x80000005, "STR_LBL_PRATIO",  5, "OPT_PRATIO"),
        (CFG_ID_PRINT_TONE,  0x80000008, "STR_LBL_PTONE",   4, "OPT_PTONE"),
        (CFG_ID_DITHER,      0x80000008, "STR_LBL_DITHER",  4, "OPT_DITHER"),
        (CFG_ID_ASPECT,      0x80000005, "STR_LBL_ASPECT",  5, "OPT_ASPECT"),
        (CFG_ID_UV_SWAP,     0x80000004, "STR_LBL_UV",      2, "OPT_UV"),
    ]:
        a.emit_bytes(struct.pack("<5I", cfg_id, img_id, a.labels[lbl_s], n_opt, a.labels[opt_lbl]))

    blob = a.build()
    assert ext_addr + len(blob) <= ext_end, f"Printer extensions overflow: 0x{ext_addr+len(blob):08X} > 0x{ext_end:08X}"
    labels = dict(a.labels)
    labels["MENU_ITEM_COUNT"] = kept_stock + 8
    return blob, labels


def assemble_shared_tables() -> tuple:
    """Places BAYER 4x4 (16 B) + 5x7 OSD FONT (215 B) inside old effect_dispatch (272 B free)."""
    a = Or1kAsm(SHARED_DATA_ADDR)
    a.label("BAYER")
    a.emit_bytes(struct.pack("<16b", *BAYER_4X4))
    a.align(4)
    a.label("FONT")
    a.emit_bytes(pack_font_table())
    blob = a.build()
    assert SHARED_DATA_ADDR + len(blob) <= EPILOGUE_ADDR
    return blob, dict(a.labels)


def assemble_printer_hook(engine_addr: int, preview_hook_addr: int = None) -> bytes:
    """
    Hooks effect_dispatch @ 0x02020060:
      Entry state: r3=y_buf, r4=uv_buf, r2=w, r6=h, r8=SysCtrl[101] (filter_id)
      Calls live_print_preview_hook (which runs live B&W thermal preview if enabled, else tail-jumps to engine_addr),
      and jumps to epilogue 0x02020188.
    """
    a = Or1kAsm(HOOK_ADDR)
    a.ori(7, 8, 0)
    a.ori(5, 2, 0)
    a.jal(preview_hook_addr if preview_hook_addr else engine_addr)
    a.j(EPILOGUE_ADDR)
    blob = a.build()
    assert HOOK_ADDR + len(blob) <= SHARED_DATA_ADDR
    return blob


def assemble_printer_engine(
    selected_filters: list,
    engine_addr: int,
    engine_end: int,
    shared_labels: dict,
    uv_swap: bool = False,
    dither: str = "medium",
    osd_banner: bool = True,
) -> bytes:
    """
    Assembles the high-speed 128-entry LUT OR1K filter engine for the 2512J Printer Camera,
    wired to 2512J's live Settings Menu configValue[101..103] (0x0207CF94..0x0207CF9C).
    """
    from sdk.patcher import assemble_engine as _base_assemble

    import sdk.patcher as _p
    old_vals = (
        _p.ENGINE_ADDR, _p.ENGINE_MAX_END, _p.MAX_FILTERS,
        _p.CFG_ADDR_PROPORTIONS, _p.CFG_ADDR_UV_SWAP, _p.CFG_ADDR_DITHER,
    )
    try:
        _p.ENGINE_ADDR = engine_addr
        _p.ENGINE_MAX_END = engine_end
        _p.MAX_FILTERS = MAX_FILTERS_EXPANDED
        _p.CFG_ADDR_PROPORTIONS = CFG_ADDR_ASPECT
        _p.CFG_ADDR_UV_SWAP = CFG_ADDR_UV_SWAP
        _p.CFG_ADDR_DITHER = CFG_ADDR_DITHER
        return _base_assemble(
            selected_filters,
            uv_swap=uv_swap,
            aspect="original",
            dither=dither,
            osd_banner=osd_banner,
            menu_labels=shared_labels,
        )
    finally:
        (
            _p.ENGINE_ADDR, _p.ENGINE_MAX_END, _p.MAX_FILTERS,
            _p.CFG_ADDR_PROPORTIONS, _p.CFG_ADDR_UV_SWAP, _p.CFG_ADDR_DITHER,
        ) = old_vals


def apply_printer_date_stamp(raw: bytearray, style: str = "stock") -> None:
    if style not in DATE_STAMP_STYLES:
        raise ValueError(f"Unknown date stamp style '{style}'")
    cfg = DATE_STAMP_STYLES[style]
    if cfg["font"] is None and cfg["yuv"] is None:
        return

    def s2f(addr: int) -> int:
        return (addr - BASE_SDRAM) + FLASH_SDRAM_BASE

    if cfg["yuv"] is not None:
        y_val, u_val, v_val = cfg["yuv"]
        struct.pack_into("<I", raw, s2f(WM_COLOR_Y_SDRAM), 0x9C600000 | (y_val & 0xFF))
        struct.pack_into("<I", raw, s2f(WM_COLOR_U_SDRAM), 0x9C400000 | (u_val & 0xFF))
        struct.pack_into("<III", raw, s2f(WM_COLOR_V_SDRAM), 0x9C400000 | (v_val & 0xFF), 0x9C63FFFC, 0xD4031000)

    font_kind = cfg["font"]
    if font_kind:
        for ch in "0123456789/-: ":
            c = ord(ch)
            idx = (c - 32) if c <= 33 else (c - 33)
            ptr = struct.unpack_from("<I", raw, s2f(WM_FONT_TABLE_MAIN + idx * 4))[0]
            if not (0x02000000 <= ptr < 0x02080000):
                continue
            foff = s2f(ptr)
            gw, gh = raw[foff], raw[foff + 1]
            if gw == 0 or gh == 0 or gw > 64 or gh > 96:
                continue
            if gh >= 32:
                bits = _render_7seg_large(ch, gw, gh) if font_kind == "seven_seg" else _render_vhs_large(ch, gw, gh)
            else:
                bits = _render_small(ch, font_kind, gw, gh)
            raw[foff + 2 : foff + 2 + len(bits)] = bits


def build_printer_firmware(
    base_bin: str,
    selected_filters: list,
    out_dir: str = "printer_out",
    uv_swap: bool = True,
    dither: str = "medium",
    osd_banner: bool = True,
    date_style: str = "film90s",
    gb_ui_theme: bool = True,
    gb_borders_pack: bool = True,
    hide_games_music: bool = True,
    usb_print_unlock: bool = True,
    gbc_exact_print: bool = True,
    zoom_to_border: bool = True,
    mute_boot_music: bool = True,
    auto_delete_destbin: bool = True,
    strip_games: bool = False,
    strip_music: bool = False,
    strip_languages: bool = False,
    mute_audio: bool = True,
    resource_overrides: dict = None,
    render_preview: bool = True,
) -> dict:
    raw = bytearray(open(base_bin, "rb").read())
    if len(raw) < 0x100000 or raw[4:8] != b"BLDR":
        raise ValueError(f"{base_bin} is not a valid 2512J BLDR firmware.")

    orig_res_sec_count = struct.unpack_from("<I", raw, 0x1C)[0]

    # Always prefer the proven-safe isolated usereffect region (0x020534B0, fits up to 22 filters).
    # Place printer extensions (Settings Menu + PowerOff USB wake + GBC Exact Print hooks) in
    # reclaimed dead Game SDRAM (0x0201BA60) when Games are hidden, or at tail of engine otherwise.
    if strip_games and len(selected_filters) > MAX_FILTERS_STANDARD:
        ext_addr = GAME_CODE_ADDR
        ext_blob, ext_labels = assemble_printer_extensions(raw, selected_filters, ext_addr, GAME_CODE_END)
        engine_addr = (ext_addr + len(ext_blob) + 15) & ~15
        engine_end = GAME_CODE_END
        max_f = MAX_FILTERS_EXPANDED
    else:
        ext_addr = GAME_CODE_ADDR if (hide_games_music or strip_games) else None
        engine_addr, engine_end = USEREFFECT_ADDR, USEREFFECT_END
        max_f = MAX_FILTERS_EXPANDED if strip_games else MAX_FILTERS_STANDARD
        if ext_addr is not None:
            ext_blob, ext_labels = assemble_printer_extensions(raw, selected_filters, ext_addr, GAME_CODE_END)
        else:
            ext_blob, ext_labels = b"", {}

    if not (1 <= len(selected_filters) <= max_f):
        raise ValueError(f"Select 1..{max_f} filters (got {len(selected_filters)}).")

    shared_blob, shared_labels = assemble_shared_tables()
    combined_labels = dict(shared_labels)
    combined_labels.update(ext_labels)
    engine = assemble_printer_engine(
        selected_filters,
        engine_addr=engine_addr,
        engine_end=engine_end,
        shared_labels=combined_labels,
        uv_swap=uv_swap,
        dither=dither,
        osd_banner=osd_banner,
    )
    hook = assemble_printer_hook(engine_addr)

    # Simulate EVERY filter on the OR1K CPU emulator!
    tw, th = 128, 80
    base_y, base_uv = make_test_scene_nv12(tw, th, uv_swap=uv_swap)
    total_tiles = len(selected_filters) + 1
    cols = min(4, total_tiles)
    rows = (total_tiles + cols - 1) // cols
    sheet = bytearray(cols * tw * rows * th * 3)

    def blit(idx, rgb):
        cx, cy = (idx % cols) * tw, (idx // cols) * th
        for y in range(th):
            src = y * tw * 3
            dst = ((cy + y) * (cols * tw) + cx) * 3
            sheet[dst : dst + tw * 3] = rgb[src : src + tw * 3]

    blit(0, nv12_to_rgb(base_y, base_uv, tw, th, uv_swap=uv_swap))
    ro_sim = [(SHARED_DATA_ADDR, shared_blob), (CFG_ADDR_ASPECT, b"\x00" * 40)]
    if ext_blob:
        ro_sim.append((ext_addr, ext_blob))
    sim_stats = []
    for i, f in enumerate(selected_filters):
        yb, uvb = bytearray(base_y), bytearray(base_uv)
        steps = simulate_or1k(engine, engine_addr, yb, uvb, tw, th, i, extra_ro=ro_sim)
        est_ms = (steps * 2.0) / 120_000.0
        sim_stats.append((i, f["id"], f["name"], steps, est_ms))
        blit(i + 1, nv12_to_rgb(yb, uvb, tw, th, uv_swap=uv_swap))

    def write_sdram(sdram_addr: int, data: bytes):
        foff = (sdram_addr - BASE_SDRAM) + FLASH_SDRAM_BASE
        raw[foff : foff + len(data)] = data

    # Apply SDRAM patches
    write_sdram(HOOK_ADDR, hook)
    write_sdram(SHARED_DATA_ADDR, shared_blob)
    write_sdram(engine_addr, engine)
    if ext_blob:
        write_sdram(ext_addr, ext_blob)

        # 1. Fix Power-Off USB freeze: replace infinite while(1) halt with Power-Key-to-Wake reboot!
        po_j = Or1kAsm(POWEROFF_HALT_ADDR)
        po_j.j(ext_labels["poweroff_usb_wait"])
        write_sdram(POWEROFF_HALT_ADDR, po_j.build())

        # 2. Preserve Game Boy Camera filter dithering & margin-free cropping on ALL thermal print paths!
        if gbc_exact_print:
            # REAL Photo Mode print (0x0204BAC0):
            pfp = Or1kAsm(PRINTER_FILE_PREP_CALL); pfp.jal(ext_labels["printer_prep_hook"]); write_sdram(PRINTER_FILE_PREP_CALL, pfp.build())
            pfd = Or1kAsm(PRINTER_FILE_DITHER_CALL); pfd.jal(ext_labels["printer_dither_hook"]); write_sdram(PRINTER_FILE_DITHER_CALL, pfd.build())
            pfr = Or1kAsm(PRINTER_FILE_POST_CALL); pfr.jal(ext_labels["printer_post_reload_border"]); write_sdram(PRINTER_FILE_POST_CALL, pfr.build())
            # Secondary Photo print (0x0204BC90) + Playback/SD/USB print (0x0204BD90):
            pp = Or1kAsm(PRINTER_PHOTO_PREP_CALL); pp.jal(ext_labels["printer_prep_hook"]); write_sdram(PRINTER_PHOTO_PREP_CALL, pp.build())
            pd1 = Or1kAsm(PRINTER_PHOTO_DITHER_CALL); pd1.jal(ext_labels["printer_dither_hook"]); write_sdram(PRINTER_PHOTO_DITHER_CALL, pd1.build())
            pd2 = Or1kAsm(PRINTER_PLAYBACK_DITHER_CALL); pd2.jal(ext_labels["printer_dither_hook"]); write_sdram(PRINTER_PLAYBACK_DITHER_CALL, pd2.build())
            prb = Or1kAsm(PRINTER_PHOTO_POST_CALL); prb.jal(ext_labels["printer_post_reload_border"]); write_sdram(PRINTER_PHOTO_POST_CALL, prb.build())
            # Hold Printer button in Camera Mode & SD Print Mode -> opens dedicated popup Print Menu!
            pbt = Or1kAsm(PHOTO_PRINT_BTN_CHK); pbt.j(ext_labels["print_btn_dispatch"]); write_sdram(PHOTO_PRINT_BTN_CHK, pbt.build())
            pbp = Or1kAsm(PLAYBACK_PRINT_BTN_CHK); pbp.j(ext_labels["pb_print_btn_dispatch"]); write_sdram(PLAYBACK_PRINT_BTN_CHK, pbp.build())
            # USB Mode Select (USB Print / Data Transfer / Webcam Mode + live Webcam filters!)
            umo = Or1kAsm(USB_MODE_OVERRIDE_ADDR); umo.j(ext_labels["usb_mode_override_hook"]); write_sdram(USB_MODE_OVERRIDE_ADDR, umo.build())
            uop = Or1kAsm(USB_OPEN_REG_CALL); uop.jal(ext_labels["usb_open_post_hook"]); write_sdram(USB_OPEN_REG_CALL, uop.build())
            # USB Direct Print: auto-print USBPRINT.JPG on USB eject / Mass Storage exit!
            udp = Or1kAsm(USB_CLOSE_REMOUNT_CALL); udp.jal(ext_labels["usb_direct_print_hook"]); write_sdram(USB_CLOSE_REMOUNT_CALL, udp.build())
            # Main-thread 1s tick + Photo Open boot defaults (Date OFF, Sound OFF, Game Boy Pocket default!)
            write_sdram(PHOTO_500MS_TBL_ENTRY, struct.pack("<I", ext_labels["photo_ui_border_sync_tick"]))
            write_sdram(PHOTO_OPEN_TBL_ENTRY, struct.pack("<I", ext_labels["photo_open_hook"]))
            # Print Menu Back & Menu buttons -> return straight to Camera Mode (NOT Main Menu!) + instant border preview!
            pmb = Or1kAsm(MENU_ITEM_BACK_HOOK); pmb.j(ext_labels["print_menu_back_hook"]); write_sdram(MENU_ITEM_BACK_HOOK, pmb.build())
            pmm = Or1kAsm(MENU_ITEM_MENU_HOOK); pmm.j(ext_labels["print_menu_menu_hook"]); write_sdram(MENU_ITEM_MENU_HOOK, pmm.build())
            # Video Mode UP/DOWN -> cycle ALL custom filters in Video Mode too!
            vfd = Or1kAsm(VIDEO_DOWN_KEY_ADDR); vfd.j(ext_labels["video_filter_down"]); write_sdram(VIDEO_DOWN_KEY_ADDR, vfd.build())
            vfu = Or1kAsm(VIDEO_UP_KEY_ADDR); vfu.j(ext_labels["video_filter_up"]); write_sdram(VIDEO_UP_KEY_ADDR, vfu.build())

        # 3. Clean button separation:
        #    - Short-press UP/DOWN: cycles ONLY Normal <-> Custom Filters (never touches borders!)
        #    - Hold UP/DOWN (replaces Zoom): cycles ONLY Border Overlays (OFF <-> #1..#17) & auto-fits Proportions!
        #    - Kill Autofocus trigger on Hold-UP/DOWN release (clear SysCtrl[117]=0 & exit cleanly!)
        #    - Patch capture compositing checks (0x020074B0 & 0x02007880) to check SysCtrl[102]!=0.
        if zoom_to_border:
            sd = Or1kAsm(PHOTO_SHORT_DOWN_ADDR); sd.j(ext_labels["filter_short_down"]); write_sdram(PHOTO_SHORT_DOWN_ADDR, sd.build())
            su = Or1kAsm(PHOTO_SHORT_UP_ADDR); su.j(ext_labels["filter_short_up"]); write_sdram(PHOTO_SHORT_UP_ADDR, su.build())
            zd = Or1kAsm(PHOTO_HOLD_DOWN_ZOOM_ADDR); zd.j(ext_labels["border_hold_down"]); write_sdram(PHOTO_HOLD_DOWN_ZOOM_ADDR, zd.build())
            zu = Or1kAsm(PHOTO_HOLD_UP_ZOOM_ADDR); zu.j(ext_labels["border_hold_up"]); write_sdram(PHOTO_HOLD_UP_ZOOM_ADDR, zu.build())
            afd = Or1kAsm(PHOTO_DOWN_AF_REL_ADDR); afd.sb(117, 18, 0); afd.j(PHOTO_DOWN_EXIT_ADDR); write_sdram(PHOTO_DOWN_AF_REL_ADDR, afd.build())
            afu = Or1kAsm(PHOTO_UP_AF_REL_ADDR); afu.sb(117, 14, 0); afu.j(PHOTO_UP_EXIT_ADDR); write_sdram(PHOTO_UP_AF_REL_ADDR, afu.build())
            cb1 = Or1kAsm(CAPTURE_BORDER_CHK1); cb1.lbz(2, 102, 20); cb1.sfnei(2, 0); write_sdram(CAPTURE_BORDER_CHK1, cb1.build())
            cb2 = Or1kAsm(CAPTURE_BORDER_CHK2); cb2.lbz(2, 102, 14); cb2.sfnei(2, 0); write_sdram(CAPTURE_BORDER_CHK2, cb2.build())
            # Live Preview Border Blit: allow 0x0203EC7C to draw active GBC Border ON TOP of live camera & filters!
            lb1 = Or1kAsm(LIVE_BORDER_SITE1); lb1.nop(); lb1.nop(); lb1.nop(); lb1.lwz(3, 4, 2); write_sdram(LIVE_BORDER_SITE1, lb1.build())
            lb2 = Or1kAsm(LIVE_BORDER_SITE2); lb2.nop(); lb2.nop(); lb2.nop(); write_sdram(LIVE_BORDER_SITE2, lb2.build())
            lb3 = Or1kAsm(LIVE_BORDER_SITE3); lb3.nop(); lb3.nop(); lb3.nop(); write_sdram(LIVE_BORDER_SITE3, lb3.build())
            # Jet-black chroma-key threshold (Y <= 6 transparent, so #101010 Y=16 renders PURE JET BLACK!)
            ck = Or1kAsm(CHROMA_KEY_THRESH_ADDR); ck.sfleui(11, 6); write_sdram(CHROMA_KEY_THRESH_ADDR, ck.build())

        # 3b. Auto-delete DestBin.bin from SD card after successful update
        if auto_delete_destbin:
            du = Or1kAsm(DESTBIN_POWEROFF_CALL); du.jal(ext_labels["destbin_cleanup_and_poweroff"]); write_sdram(DESTBIN_POWEROFF_CALL, du.build())

        # 4. Extend Settings Menu (15 -> 20 items: Print Dither, Print Tone, Filter Dither, Proportions, UV Swap)
        write_sdram(SETTINGS_MENUPAGE_ADDR + 12, struct.pack("<II", ext_labels["MENU_ITEM_COUNT"], ext_labels["MENU_ITEMS"]))

    # Unlock thermal printing while camera is plugged into USB!
    if usb_print_unlock:
        u1 = Or1kAsm(USB_PRINT_PHOTO_BRANCH); u1.j(0x02009958); write_sdram(USB_PRINT_PHOTO_BRANCH, u1.build())
        u2 = Or1kAsm(USB_PRINT_PLAYBACK_BRANCH); u2.j(0x0200C49C); write_sdram(USB_PRINT_PLAYBACK_BRANCH, u2.build())

    # Patch Photo Mode UP/DOWN filter bounds
    p_dn = Or1kAsm(PHOTO_DOWN_LIMIT_ADDR)
    if len(selected_filters) == 1:
        p_dn.sfgeui(3, 0)
    else:
        p_dn.sfgtui(3, len(selected_filters) - 2)
    write_sdram(PHOTO_DOWN_LIMIT_ADDR, p_dn.build())

    p_up = Or1kAsm(PHOTO_UP_WRAP_ADDR)
    p_up.addi(3, 0, len(selected_filters) - 1)
    write_sdram(PHOTO_UP_WRAP_ADDR, p_up.build())

    # Remove Games (slot 4) & Music Player (slot 5) from Main Menu (keep 0=Shoot, 1=Video, 2=Print, 3=Setup)
    if hide_games_music or strip_games or strip_music:
        m_dn = Or1kAsm(MAINMENU_DN_LIMIT_ADDR); m_dn.sfgtui(3, 2); write_sdram(MAINMENU_DN_LIMIT_ADDR, m_dn.build())
        m_up = Or1kAsm(MAINMENU_UP_WRAP_ADDR); m_up.addi(2, 0, 3); write_sdram(MAINMENU_UP_WRAP_ADDR, m_up.build())
        m_op = Or1kAsm(MAINMENU_OPEN_CLAMP_ADDR); m_op.sfleui(3, 3); write_sdram(MAINMENU_OPEN_CLAMP_ADDR, m_op.build())

    # Apply Retro Date Stamp Font & Color
    apply_printer_date_stamp(raw, style=date_style)

    # Write PCFW metadata at end of 4 MiB flash (0x3FFE00, completely outside code/sensor/resource regions)
    flags_b = (int(hide_games_music) << 0) | (int(gb_ui_theme) << 1) | (int(gb_borders_pack) << 2) | (int(usb_print_unlock) << 3) | (int(gbc_exact_print) << 4)
    ids = ",".join(f["id"] for f in selected_filters).encode("ascii")[: PCFW_META_SIZE - 9]
    meta = (struct.pack("<4sBBBB", b"PCFW", len(selected_filters), flags_b, int(uv_swap), int(osd_banner)) + ids).ljust(PCFW_META_SIZE, b"\x00")

    # Resource overrides: user custom uploads take priority, then Game Boy DMG UI Theme & 17 GBC Borders
    merged = dict(resource_overrides or {})
    if gb_ui_theme:
        for idx, blob in get_gb_theme_overrides().items():
            merged.setdefault(idx, blob)
    if gb_borders_pack:
        for idx, blob in get_gb_borders_overrides().items():
            merged.setdefault(idx, blob)
    if mute_audio:
        silent = make_silent_wav_16k()
        for idx in AUDIO_MUTE_INDICES:
            merged.setdefault(idx, silent)
    elif mute_boot_music:
        silent = make_silent_wav_16k()
        for idx in AUDIO_BOOT_SHUTDOWN_INDICES:
            merged.setdefault(idx, silent)
    if strip_languages:
        r72 = extract_printer_resource(base_bin, LANG_RESOURCE_INDEX)
        merged.setdefault(LANG_RESOURCE_INDEX, strip_languages_to_english(r72))

    if merged:
        apply_printer_resource_overrides(raw, merged)

    # Write PCFW metadata AFTER apply_printer_resource_overrides (which 0xFF-fills the tail)
    raw[PCFW_META_FLASH : PCFW_META_FLASH + len(meta)] = meta

    new_res_sec_count = struct.unpack_from("<I", raw, 0x1C)[0]
    flash_saved_bytes = (orig_res_sec_count - new_res_sec_count) * SECTOR_SIZE

    os.makedirs(out_dir, exist_ok=True)
    spi_path = os.path.join(out_dir, "printer_custom.Bin")
    sd_path = os.path.join(out_dir, "DestBin.bin")
    open(spi_path, "wb").write(raw)
    # Trim DestBin.bin to active firmware+resources (4 KB aligned, ~2.0 MB) so SD flashing
    # is 2x faster and NEVER erases top NVRAM/config sectors at 0x3FF000!
    res_start_sec = struct.unpack_from("<I", raw, 0x18)[0]
    active_end = (res_start_sec + new_res_sec_count) * SECTOR_SIZE
    sd_len = ((active_end + 4095) // 4096) * 4096
    open(sd_path, "wb").write(raw[:sd_len])

    preview_path = None
    if render_preview:
        preview_path = os.path.join(out_dir, "printer_preview.png")
        write_png(preview_path, cols * tw, rows * th, sheet)

    return {
        "spi_bin": spi_path,
        "sd_bin": sd_path,
        "preview_png": preview_path,
        "engine_addr": f"0x{engine_addr:08X}",
        "engine_bytes": len(engine),
        "engine_cap": engine_end - engine_addr,
        "engine_free": (engine_end - engine_addr) - len(engine),
        "max_filters": max_f,
        "date_style": date_style,
        "dither": dither,
        "osd_banner": osd_banner,
        "gb_ui_theme": gb_ui_theme,
        "hide_games_music": hide_games_music,
        "uv_swap": uv_swap,
        "strip_games": strip_games,
        "strip_music": strip_music,
        "strip_languages": strip_languages,
        "mute_audio": mute_audio,
        "flash_saved_bytes": flash_saved_bytes,
        "sim_stats": sim_stats,
    }
