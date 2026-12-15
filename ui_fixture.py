"""Realistic macOS-style desktop UI test fixture generator with ground-truth bounding boxes."""

from __future__ import annotations

import os
from typing import Dict, Tuple

from PIL import Image, ImageDraw, ImageFont

BBox = Tuple[int, int, int, int]  # Normalized [0..1000]: (x1, y1, x2, y2)


def _load_font(px_size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/System/Library/Fonts/SFNS.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ]
        if bold
        else [
            "/System/Library/Fonts/SFNS.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=max(8, px_size))
            except Exception:
                continue
    return ImageFont.load_default()


def generate_ui_fixture(
    width: int = 1280,
    height: int = 720,
    dark_mode_on: bool = False,
    frame_idx: int = 0,
) -> Tuple[Image.Image, Dict[str, BBox]]:
    """Generate a realistic macOS-style desktop screenshot and ground-truth [0..1000] targets.

    Args:
        width: Output image width in pixels.
        height: Output image height in pixels.
        dark_mode_on: Visual state for the Dark Mode toggle.
        frame_idx: Optional frame index to subtly vary the clock/status for multi-frame tests.

    Returns:
        (PIL.Image, targets_dict) mapping task instruction -> normalized (x1, y1, x2, y2) bbox.
    """
    img = Image.new("RGB", (width, height), (28, 42, 68))
    draw = ImageDraw.Draw(img)

    def nx(val: float) -> int:
        return int(round(val * width / 1000.0))

    def ny(val: float) -> int:
        return int(round(val * height / 1000.0))

    def nbox(x1: float, y1: float, x2: float, y2: float) -> Tuple[int, int, int, int]:
        return (nx(x1), ny(y1), nx(x2), ny(y2))

    # Wallpaper gradient
    for row in range(height):
        t = row / max(1, height - 1)
        r = int(26 + 34 * t)
        g = int(48 + 52 * t)
        b = int(96 + 68 * (1.0 - t * 0.4))
        draw.line([(0, row), (width, row)], fill=(r, g, b))

    font_sm = _load_font(int(height * 0.020))
    font_md = _load_font(int(height * 0.024))
    font_lg = _load_font(int(height * 0.032), bold=True)

    # Top macOS menu bar (0..38 in y)
    draw.rectangle(nbox(0, 0, 1000, 38), fill=(242, 244, 248))
    draw.line([nbox(0, 38, 1000, 38)[0:2], nbox(0, 38, 1000, 38)[2:4]], fill=(205, 208, 214), width=1)
    draw.text((nx(18), ny(10)), "   System Settings   File   Edit   View   Window   Help", fill=(30, 32, 36), font=font_sm)
    minute = 32 + (frame_idx % 20)
    draw.text((nx(850), ny(10)), f"Wi-Fi   Mon 8:{minute:02d} PM", fill=(30, 32, 36), font=font_sm)

    # System Settings window (x: 160..840, y: 100..820)
    win_bg = (246, 247, 250) if not dark_mode_on else (36, 38, 44)
    sidebar_bg = (232, 235, 241) if not dark_mode_on else (46, 48, 56)
    card_bg = (255, 255, 255) if not dark_mode_on else (52, 54, 62)
    text_fg = (25, 27, 32) if not dark_mode_on else (238, 240, 244)
    muted_fg = (110, 115, 125) if not dark_mode_on else (168, 174, 184)
    border_fg = (212, 216, 224) if not dark_mode_on else (75, 78, 88)

    # Window drop shadow + body
    draw.rounded_rectangle(nbox(164, 106, 844, 826), radius=max(6, nx(14)), fill=(16, 22, 34))
    draw.rounded_rectangle(nbox(160, 100, 840, 820), radius=max(6, nx(14)), fill=win_bg, outline=border_fg, width=2)

    # Sidebar (x: 160..370, y: 100..820)
    draw.rounded_rectangle(nbox(160, 100, 370, 820), radius=max(6, nx(14)), fill=sidebar_bg)
    draw.rectangle(nbox(350, 100, 370, 820), fill=sidebar_bg)
    draw.line([(nx(370), ny(100)), (nx(370), ny(820))], fill=border_fg, width=1)

    # Window traffic lights
    draw.ellipse(nbox(180, 122, 194, 146), fill=(255, 95, 86))
    draw.ellipse(nbox(202, 122, 216, 146), fill=(255, 189, 46))
    draw.ellipse(nbox(224, 122, 238, 146), fill=(39, 201, 63))

    # Search box in sidebar: (180, 175, 350, 225)
    search_box: BBox = (180, 175, 350, 225)
    draw.rounded_rectangle(
        nbox(*search_box),
        radius=max(4, nx(8)),
        fill=card_bg,
        outline=border_fg,
        width=2,
    )
    draw.text((nx(195), ny(190)), "Search settings...", fill=muted_fg, font=font_sm)

    # Sidebar items
    sidebar_items = [
        ("Wi-Fi", (52, 120, 246), False),
        ("Bluetooth", (42, 130, 235), False),
        ("Appearance", (98, 92, 235), True),
        ("Displays", (62, 165, 225), False),
        ("Battery", (52, 199, 89), False),
    ]
    sidebar_boxes: Dict[str, BBox] = {}
    for idx, (label, dot_color, selected) in enumerate(sidebar_items):
        y1 = 255 + idx * 72
        y2 = y1 + 56
        box: BBox = (176, y1, 354, y2)
        sidebar_boxes[label] = box
        if selected:
            draw.rounded_rectangle(nbox(*box), radius=max(4, nx(8)), fill=(52, 120, 246))
        draw.ellipse(nbox(190, y1 + 14, 208, y1 + 42), fill=dot_color)
        draw.text(
            (nx(220), ny(y1 + 17)),
            label,
            fill=(255, 255, 255) if selected else text_fg,
            font=font_md,
        )

    # Main panel header
    draw.text((nx(405), ny(132)), "Appearance & Display", fill=text_fg, font=font_lg)
    draw.text((nx(405), ny(178)), "Customize theme, dock behavior, and display color.", fill=muted_fg, font=font_sm)

    # Settings card 1: Dark Mode row
    draw.rounded_rectangle(nbox(405, 235, 805, 345), radius=max(5, nx(10)), fill=card_bg, outline=border_fg, width=1)
    draw.text((nx(425), ny(258)), "Dark Mode", fill=text_fg, font=font_md)
    draw.text((nx(425), ny(295)), "Use dark appearance across windows", fill=muted_fg, font=font_sm)

    # Dark Mode toggle pill: (715, 270, 785, 310)
    dark_toggle_box: BBox = (715, 270, 785, 310)
    toggle_fill = (52, 199, 89) if dark_mode_on else (188, 194, 204)
    draw.rounded_rectangle(nbox(*dark_toggle_box), radius=max(6, ny(20)), fill=toggle_fill)
    knob_x1 = 753 if dark_mode_on else 720
    knob_x2 = knob_x1 + 26
    draw.ellipse(nbox(knob_x1, 274, knob_x2, 306), fill=(255, 255, 255))

    # Settings card 2: Auto-hide Dock row
    draw.rounded_rectangle(nbox(405, 370, 805, 480), radius=max(5, nx(10)), fill=card_bg, outline=border_fg, width=1)
    draw.text((nx(425), ny(393)), "Automatically hide Dock", fill=text_fg, font=font_md)
    draw.text((nx(425), ny(430)), "Show the Dock only when pointer reaches bottom", fill=muted_fg, font=font_sm)

    dock_toggle_box: BBox = (715, 405, 785, 445)
    draw.rounded_rectangle(nbox(*dock_toggle_box), radius=max(6, ny(20)), fill=(52, 199, 89))
    draw.ellipse(nbox(753, 409, 779, 441), fill=(255, 255, 255))

    # Action buttons at bottom of main panel
    night_shift_btn: BBox = (405, 535, 575, 595)
    draw.rounded_rectangle(nbox(*night_shift_btn), radius=max(4, nx(8)), fill=card_bg, outline=border_fg, width=2)
    draw.text((nx(438), ny(555)), "Night Shift...", fill=text_fg, font=font_md)

    reset_btn: BBox = (615, 535, 805, 595)
    draw.rounded_rectangle(nbox(*reset_btn), radius=max(4, nx(8)), fill=(52, 120, 246))
    draw.text((nx(642), ny(555)), "Reset Defaults", fill=(255, 255, 255), font=font_md)

    # Bottom Dock (x: 270..730, y: 868..982)
    draw.rounded_rectangle(nbox(270, 868, 730, 982), radius=max(6, nx(18)), fill=(225, 232, 242), outline=(255, 255, 255), width=1)
    dock_apps = [
        ("Finder", (56, 152, 245)),
        ("Safari", (48, 185, 235)),
        ("Terminal", (38, 42, 50)),
        ("Notes", (245, 196, 52)),
        ("Settings", (125, 132, 144)),
    ]
    dock_boxes: Dict[str, BBox] = {}
    for idx, (app_name, color) in enumerate(dock_apps):
        x1 = 298 + idx * 84
        x2 = x1 + 64
        y1 = 885
        y2 = 965
        box = (x1, y1, x2, y2)
        dock_boxes[app_name] = box
        draw.rounded_rectangle(nbox(*box), radius=max(5, nx(12)), fill=color, outline=(255, 255, 255), width=1)
        short = app_name[:4] if app_name != "Terminal" else ">_"
        draw.text((nx(x1 + 14), ny(y1 + 26)), short, fill=(255, 255, 255), font=font_sm)

    targets: Dict[str, BBox] = {
        "Click the Dark Mode toggle switch": dark_toggle_box,
        "Click the Search settings input box in the sidebar": search_box,
        "Click the Terminal icon in the bottom dock": dock_boxes["Terminal"],
        "Click the Reset Defaults blue button": reset_btn,
        "Click the Bluetooth item in the left sidebar": sidebar_boxes["Bluetooth"],
    }
    return img, targets


def generate_ultrawide_win_fixture(
    width: int = 2560,
    height: int = 720,
    frame_idx: int = 0,
) -> Tuple[Image.Image, Dict[str, BBox]]:
    """Generate a realistic Windows 11 32:9 ultrawide multi-window desktop with small & medium targets.

    Returns (PIL.Image, targets) where each bbox is normalized [0..1000] (x1, y1, x2, y2).
    """
    img = Image.new("RGB", (width, height), (18, 24, 38))
    draw = ImageDraw.Draw(img)

    def nx(val: float) -> int:
        return int(round(val * width / 1000.0))

    def ny(val: float) -> int:
        return int(round(val * height / 1000.0))

    def nbox(x1: float, y1: float, x2: float, y2: float) -> Tuple[int, int, int, int]:
        return (nx(x1), ny(y1), nx(x2), ny(y2))

    # Wallpaper gradient
    for row in range(height):
        t = row / max(1, height - 1)
        draw.line([(0, row), (width, row)], fill=(int(16 + 18 * t), int(24 + 26 * t), int(46 + 38 * t)))

    font_xs = _load_font(max(9, int(height * 0.017)))
    font_sm = _load_font(max(10, int(height * 0.021)))
    font_md = _load_font(max(12, int(height * 0.026)), bold=True)

    # --- LEFT WINDOW: OBS Studio (x: 15..310, y: 20..910) ---
    draw.rounded_rectangle(nbox(15, 20, 310, 910), radius=8, fill=(32, 35, 44), outline=(70, 76, 92), width=2)
    draw.rectangle(nbox(15, 20, 310, 62), fill=(24, 27, 34))
    draw.text((nx(26), ny(32)), "OBS Studio 31.0 - Profile: Stream", fill=(225, 230, 240), font=font_sm)
    obs_close: BBox = (292, 24, 308, 58)
    draw.rectangle(nbox(*obs_close), fill=(180, 48, 54))
    draw.text((nx(297), ny(30)), "X", fill=(255, 255, 255), font=font_sm)
    # Preview canvas
    draw.rectangle(nbox(30, 82, 295, 560), fill=(12, 14, 18), outline=(58, 64, 78), width=1)
    draw.text((nx(115), ny(300)), "Live Preview 16:9", fill=(115, 125, 145), font=font_md)
    # Controls dock (bottom-right of OBS)
    obs_record_btn: BBox = (210, 620, 295, 675)
    draw.rounded_rectangle(nbox(*obs_record_btn), radius=6, fill=(56, 62, 78), outline=(100, 110, 130), width=1)
    draw.text((nx(220), ny(637)), "Start Recording", fill=(240, 244, 250), font=font_xs)
    obs_settings_btn: BBox = (210, 760, 295, 815)
    draw.rounded_rectangle(nbox(*obs_settings_btn), radius=6, fill=(56, 62, 78), outline=(100, 110, 130), width=1)
    draw.text((nx(232), ny(778)), "Settings", fill=(240, 244, 250), font=font_sm)

    # --- CENTER WINDOW: Google Chrome / YouTube (x: 328..668, y: 18..912) ---
    draw.rounded_rectangle(nbox(328, 18, 668, 912), radius=8, fill=(20, 20, 22), outline=(82, 92, 112), width=2)
    # Tab strip (y: 18..64)
    draw.rectangle(nbox(328, 18, 668, 64), fill=(32, 34, 40))
    draw.rounded_rectangle(nbox(336, 26, 424, 64), radius=6, fill=(52, 55, 64))
    draw.text((nx(346), ny(36)), "YouTube - Home", fill=(245, 247, 252), font=font_xs)
    chrome_tab2: BBox = (430, 26, 514, 64)
    draw.rounded_rectangle(nbox(*chrome_tab2), radius=6, fill=(40, 43, 50))
    draw.text((nx(440), ny(36)), "X / Feed", fill=(185, 192, 206), font=font_xs)
    chrome_new_tab: BBox = (520, 30, 536, 58)
    draw.rounded_rectangle(nbox(*chrome_new_tab), radius=4, fill=(60, 64, 74))
    draw.text((nx(525), ny(33)), "+", fill=(240, 244, 250), font=font_sm)
    chrome_close: BBox = (650, 22, 666, 58)
    draw.rectangle(nbox(*chrome_close), fill=(175, 45, 52))
    draw.text((nx(655), ny(30)), "X", fill=(255, 255, 255), font=font_sm)
    # Address bar (y: 66..118)
    draw.rectangle(nbox(328, 64, 668, 120), fill=(44, 47, 56))
    chrome_url_bar: BBox = (376, 74, 616, 110)
    draw.rounded_rectangle(nbox(*chrome_url_bar), radius=10, fill=(28, 30, 36), outline=(88, 96, 114), width=1)
    draw.text((nx(388), ny(83)), "https://www.youtube.com", fill=(215, 222, 235), font=font_xs)
    # YouTube header + Search box
    draw.rectangle(nbox(328, 120, 668, 190), fill=(18, 18, 20))
    draw.rounded_rectangle(nbox(342, 138, 376, 174), radius=5, fill=(230, 34, 34))
    draw.text((nx(353), ny(146)), ">", fill=(255, 255, 255), font=font_sm)
    draw.text((nx(382), ny(144)), "YouTube", fill=(255, 255, 255), font=font_md)
    yt_search_box: BBox = (446, 136, 578, 178)
    draw.rounded_rectangle(nbox(*yt_search_box), radius=12, fill=(28, 28, 32), outline=(80, 82, 90), width=1)
    draw.text((nx(458), ny(148)), "Search", fill=(155, 160, 172), font=font_xs)
    yt_search_btn: BBox = (580, 136, 606, 178)
    draw.rounded_rectangle(nbox(*yt_search_btn), radius=10, fill=(52, 54, 60), outline=(92, 96, 108), width=1)
    draw.text((nx(587), ny(148)), "Go", fill=(235, 238, 245), font=font_xs)
    # Video player + Subscribe button
    draw.rectangle(nbox(344, 212, 650, 620), fill=(36, 44, 64), outline=(64, 74, 96), width=1)
    draw.text((nx(436), ny(400)), "Local AI Benchmarks 2026", fill=(240, 245, 255), font=font_md)
    yt_subscribe_btn: BBox = (584, 646, 646, 698)
    draw.rounded_rectangle(nbox(*yt_subscribe_btn), radius=14, fill=(242, 244, 248))
    draw.text((nx(594), ny(663)), "Subscribe", fill=(18, 20, 24), font=font_xs)

    # --- RIGHT WINDOW: Microsoft Edge + Copilot Sidebar (x: 686..986, y: 20..912) ---
    draw.rounded_rectangle(nbox(686, 20, 986, 912), radius=8, fill=(28, 32, 42), outline=(74, 86, 108), width=2)
    draw.rectangle(nbox(686, 20, 986, 66), fill=(34, 40, 52))
    draw.rounded_rectangle(nbox(696, 28, 804, 66), radius=6, fill=(50, 58, 74))
    draw.text((nx(706), ny(38)), "GitHub - freefall", fill=(240, 245, 252), font=font_xs)
    edge_new_tab: BBox = (812, 32, 828, 60)
    draw.rounded_rectangle(nbox(*edge_new_tab), radius=4, fill=(62, 70, 88))
    draw.text((nx(817), ny(35)), "+", fill=(245, 248, 255), font=font_sm)
    # Edge address bar + Refresh
    draw.rectangle(nbox(686, 66, 986, 120), fill=(42, 48, 62))
    edge_refresh: BBox = (706, 76, 722, 110)
    draw.rounded_rectangle(nbox(*edge_refresh), radius=4, fill=(64, 72, 90))
    draw.text((nx(710), ny(83)), "R", fill=(240, 244, 250), font=font_xs)
    edge_url_bar: BBox = (730, 76, 910, 110)
    draw.rounded_rectangle(nbox(*edge_url_bar), radius=10, fill=(24, 28, 36), outline=(84, 96, 118), width=1)
    draw.text((nx(742), ny(85)), "https://github.com/tonyd2wild/freefall", fill=(210, 220, 236), font=font_xs)
    # Copilot sidebar on right edge of Edge (x: 888..984, y: 122..908)
    draw.rectangle(nbox(888, 122, 984, 908), fill=(34, 38, 52), outline=(88, 108, 152), width=1)
    draw.text((nx(898), ny(138)), "Copilot", fill=(125, 211, 252), font=font_sm)
    copilot_close: BBox = (964, 132, 980, 164)
    draw.rounded_rectangle(nbox(*copilot_close), radius=4, fill=(175, 52, 62))
    draw.text((nx(969), ny(139)), "X", fill=(255, 255, 255), font=font_xs)

    # --- BOTTOM WINDOWS 11 TASKBAR (y: 942..1000) ---
    draw.rectangle(nbox(0, 942, 1000, 1000), fill=(22, 26, 34))
    draw.line([(0, ny(942)), (width, ny(942))], fill=(62, 70, 86), width=1)
    tb_apps = [
        ("Start", (56, 152, 245)),
        ("Explorer", (235, 185, 52)),
        ("Chrome", (234, 67, 53)),
        ("Edge", (34, 168, 220)),
        ("Notepad", (120, 195, 240)),
        ("Calc", (100, 200, 140)),
    ]
    tb_boxes: Dict[str, BBox] = {}
    start_x = 428
    for idx, (label, color) in enumerate(tb_apps):
        x1 = start_x + idx * 24
        x2 = x1 + 18
        box: BBox = (x1, 952, x2, 992)
        tb_boxes[label] = box
        draw.rounded_rectangle(nbox(*box), radius=4, fill=color)
        draw.text((nx(x1 + 3), ny(963)), label[0], fill=(255, 255, 255), font=font_xs)

    targets: Dict[str, BBox] = {
        "Click the Settings button in OBS Studio": obs_settings_btn,
        "Click the Start Recording button in OBS Studio": obs_record_btn,
        "Click the red X close button on OBS Studio": obs_close,
        "Click the X / Feed tab in Google Chrome": chrome_tab2,
        "Click the + new tab button in Google Chrome": chrome_new_tab,
        "Click the Google Chrome address bar": chrome_url_bar,
        "Click the YouTube Search input box": yt_search_box,
        "Click the white Subscribe button on YouTube": yt_subscribe_btn,
        "Click the + new tab button in Microsoft Edge": edge_new_tab,
        "Click the Microsoft Edge address bar": edge_url_bar,
        "Click the red X button to close the Copilot sidebar in Edge": copilot_close,
        "Click the Notepad icon on the Windows taskbar": tb_boxes["Notepad"],
    }
    return img, targets
