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
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold else "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ]
        if bold
        else [
            "/System/Library/Fonts/SFNS.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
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
