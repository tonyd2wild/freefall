"""Cross-platform screen capture, OS input control, VLM visual aids, and TTS helpers (macOS + Windows)."""

from __future__ import annotations

import base64
import ctypes
import io
import math
import os
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from ui_fixture import generate_ui_fixture

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"

if IS_MAC:
    import Quartz  # type: ignore

if IS_WIN:
    try:
        _set_dpi_ctx = ctypes.windll.user32.SetProcessDpiAwarenessContext
        _set_dpi_ctx.argtypes = [ctypes.c_void_p]
        _set_dpi_ctx.restype = ctypes.c_bool
        if not _set_dpi_ctx(ctypes.c_void_p(-4)):  # PER_MONITOR_AWARE_V2
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

MAC_APP_ALIASES: Dict[str, str] = {
    "imessenger": "Messages",
    "imessage": "Messages",
    "messages": "Messages",
    "chrome": "Google Chrome",
    "google chrome": "Google Chrome",
    "vscode": "Visual Studio Code",
    "vs code": "Visual Studio Code",
    "code": "Visual Studio Code",
    "settings": "System Settings",
    "system settings": "System Settings",
    "system preferences": "System Settings",
    "finder": "Finder",
    "terminal": "Terminal",
    "iterm": "iTerm",
    "iterm2": "iTerm",
    "spotify": "Spotify",
    "discord": "Discord",
    "obsidian": "Obsidian",
    "notes": "Notes",
    "calculator": "Calculator",
    "safari": "Safari",
    "slack": "Slack",
    "mail": "Mail",
    "calendar": "Calendar",
    "facetime": "FaceTime",
    "music": "Music",
    "preview": "Preview",
    "gravity": "Antigravity",
    "antigravity": "Antigravity",
}

WIN_APP_ALIASES: Dict[str, str] = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "notepad": "notepad",
    "calculator": "calc",
    "calc": "calc",
    "terminal": "wt",
    "windows terminal": "wt",
    "powershell": "powershell",
    "cmd": "cmd",
    "explorer": "explorer",
    "file explorer": "explorer",
    "finder": "explorer",
    "vscode": "code",
    "vs code": "code",
    "code": "code",
    "settings": "ms-settings:",
    "system settings": "ms-settings:",
    "spotify": "spotify:",
    "discord": "discord:",
    "slack": "slack",
    "obsidian": "obsidian:",
}

MAC_KEYCODE_MAP: Dict[str, int] = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19,
    "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28,
    "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "enter": 36,
    "return": 36, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43,
    "/": 44, "n": 45, "m": 46, ".": 47, "tab": 48, "space": 49, "`": 50,
    "backspace": 51, "delete": 51, "esc": 53, "escape": 53,
    "left": 123, "right": 124, "down": 125, "up": 126,
}

WIN_VK_MAP: Dict[str, int] = {
    "backspace": 0x08, "delete": 0x2E, "tab": 0x09, "enter": 0x0D, "return": 0x0D,
    "shift": 0x10, "ctrl": 0x11, "control": 0x11, "cmd": 0x11, "command": 0x11,
    "alt": 0x12, "option": 0x12, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "win": 0x5B, "windows": 0x5B, "super": 0x5B,
    "0": 0x30, "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34,
    "5": 0x35, "6": 0x36, "7": 0x37, "8": 0x38, "9": 0x39,
    "a": 0x41, "b": 0x42, "c": 0x43, "d": 0x44, "e": 0x45, "f": 0x46, "g": 0x47,
    "h": 0x48, "i": 0x49, "j": 0x4A, "k": 0x4B, "l": 0x4C, "m": 0x4D, "n": 0x4E,
    "o": 0x4F, "p": 0x50, "q": 0x51, "r": 0x52, "s": 0x53, "t": 0x54, "u": 0x55,
    "v": 0x56, "w": 0x57, "x": 0x58, "y": 0x59, "z": 0x5A,
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
    "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
}

_RULER_FONT: Optional[ImageFont.ImageFont | ImageFont.FreeTypeFont] = None


def _get_ruler_font() -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    global _RULER_FONT
    if _RULER_FONT is not None:
        return _RULER_FONT
    candidates = [
        "/System/Library/Fonts/SFNS.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                _RULER_FONT = ImageFont.truetype(path, size=11)
                return _RULER_FONT
            except Exception:
                continue
    _RULER_FONT = ImageFont.load_default()
    return _RULER_FONT


def sanitize_text(text: str) -> str:
    """Strip lone UTF-16 surrogates so JSON/UTF-8 encoding and OS APIs never crash."""
    return text.encode("utf-8", errors="ignore").decode("utf-8")


def check_accessibility_trusted() -> bool:
    """Return True if input control permission is granted."""
    if not IS_MAC:
        return True
    try:
        app_services = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        app_services.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(app_services.AXIsProcessTrusted())
    except Exception:
        return False


def check_screen_recording_trusted() -> bool:
    """Return True if screen capture permission is granted."""
    if not IS_MAC:
        return True
    try:
        return bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:
        return False


def get_logical_screen_size() -> Tuple[float, float]:
    """Return primary display (width, height) in OS logical/input coordinates."""
    if IS_MAC:
        bounds = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
        return float(bounds.size.width), float(bounds.size.height)
    if IS_WIN:
        user32 = ctypes.windll.user32
        return float(user32.GetSystemMetrics(0)), float(user32.GetSystemMetrics(1))
    return 1920.0, 1080.0


def get_mouse_pos() -> Tuple[float, float]:
    if IS_MAC:
        ev = Quartz.CGEventCreate(None)
        pt = Quartz.CGEventGetLocation(ev)
        return float(pt.x), float(pt.y)
    if IS_WIN:
        class _POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        pt = _POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return float(pt.x), float(pt.y)
    return 0.0, 0.0


def user_moved_mouse(last_cursor: Optional[Tuple[float, float]], threshold_px: float = 30.0) -> Tuple[bool, float]:
    if last_cursor is None:
        return False, 0.0
    cur_x, cur_y = get_mouse_pos()
    dist = math.hypot(cur_x - last_cursor[0], cur_y - last_cursor[1])
    return dist > threshold_px, dist


def open_app(name: str) -> str:
    """Launch or focus an application by spoken alias or executable/bundle name."""
    raw = sanitize_text(name).strip()
    if not raw:
        return ""
    if IS_MAC:
        resolved = MAC_APP_ALIASES.get(raw.lower(), raw)
        subprocess.Popen(["open", "-a", resolved], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return resolved
    if IS_WIN:
        resolved = WIN_APP_ALIASES.get(raw.lower(), raw)
        subprocess.Popen(
            ["cmd", "/c", "start", "", resolved],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return resolved
    return raw


def move_window_win(name: str, position: str = "center") -> bool:
    """Find a visible top-level Windows window by title or exe alias and reposition/focus it."""
    if not IS_WIN:
        return False
    query = sanitize_text(name).strip().lower()
    pos = sanitize_text(position).strip().lower() or "center"
    if not query:
        return False

    alias_proc = WIN_APP_ALIASES.get(query, query).rstrip(":")
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi

    class _RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    matches: List[Tuple[int, int, str]] = []  # (score, hwnd, title)

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _enum_cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        tl = title.lower()
        if "freefall" in tl:
            return True

        proc_name = ""
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value:
            hproc = kernel32.OpenProcess(0x0400 | 0x0010, False, pid.value)  # QUERY_INFO | VM_READ
            if hproc:
                try:
                    pbuf = ctypes.create_unicode_buffer(260)
                    if psapi.GetModuleBaseNameW(hproc, None, pbuf, 260) > 0:
                        proc_name = os.path.splitext(pbuf.value)[0].lower()
                finally:
                    kernel32.CloseHandle(hproc)

        score = 0
        if proc_name and (proc_name == alias_proc or proc_name == query):
            score += 4
        elif proc_name and (alias_proc in proc_name or query in proc_name):
            score += 2
        if query in tl:
            score += 3
        elif alias_proc and alias_proc in tl:
            score += 2
        if score > 0:
            matches.append((score, hwnd, title))
        return True

    user32.EnumWindows(_enum_cb, 0)
    if not matches:
        return False

    matches.sort(key=lambda item: item[0], reverse=True)
    hwnd = matches[0][1]

    if pos == "minimize":
        user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
        return True
    if pos == "maximize":
        user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
        user32.SetForegroundWindow(hwnd)
        return True

    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    wa = _RECT()
    user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(wa), 0)  # SPI_GETWORKAREA
    wa_w = max(800, wa.right - wa.left)
    wa_h = max(600, wa.bottom - wa.top)

    wr = _RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(wr))
    cur_w = max(640, min(wa_w, wr.right - wr.left))
    cur_h = max(480, min(wa_h, wr.bottom - wr.top))

    is_ultrawide = (wa_w / float(wa_h)) >= 2.2
    if pos in ("left", "left_half"):
        new_w = int(wa_w * (0.34 if is_ultrawide else 0.5))
        new_h = wa_h
        new_x, new_y = wa.left, wa.top
    elif pos in ("right", "right_half"):
        new_w = int(wa_w * (0.34 if is_ultrawide else 0.5))
        new_h = wa_h
        new_x, new_y = wa.right - new_w, wa.top
    else:  # center / middle
        # On ultrawide, keep comfortable width (~38%-45% of screen if current window is too narrow or huge)
        new_w = cur_w if (not is_ultrawide or 0.25 * wa_w <= cur_w <= 0.65 * wa_w) else int(wa_w * 0.42)
        new_h = cur_h if cur_h >= 0.6 * wa_h else int(wa_h * 0.88)
        new_x = wa.left + (wa_w - new_w) // 2
        new_y = wa.top + (wa_h - new_h) // 2

    user32.SetWindowPos(hwnd, 0, new_x, new_y, new_w, new_h, 0x0040)  # SWP_SHOWWINDOW
    user32.SetForegroundWindow(hwnd)
    return True


def draw_vlm_aids(
    img: Image.Image,
    last_click: Optional[Tuple[float, float]] = None,
    draw_ruler: bool = True,
) -> Image.Image:
    """Draw compact 0..1000 edge ruler ticks and last-click crosshair on the VLM copy only."""
    if not draw_ruler and last_click is None:
        return img
    out = img.copy()
    draw = ImageDraw.Draw(out)
    w, h = out.size
    font = _get_ruler_font()

    if draw_ruler:
        top_y = 2
        for val in range(50, 1000, 50):
            px = int(round(val * w / 1000.0))
            py = int(round(val * h / 1000.0))
            major = val % 100 == 0
            tick_len = 8 if major else 4
            draw.line([(px, 0), (px, tick_len)], fill=(56, 189, 248), width=1)
            draw.line([(0, py), (tick_len, py)], fill=(56, 189, 248), width=1)
            if major:
                label = str(val)
                draw.rectangle([px - 13, top_y, px + 13, top_y + 12], fill=(10, 14, 22))
                draw.text((px - 11, top_y), label, fill=(125, 211, 252), font=font)
                draw.rectangle([9, py - 7, 34, py + 7], fill=(10, 14, 22))
                draw.text((11, py - 6), label, fill=(125, 211, 252), font=font)

    if last_click is not None:
        nx, ny = last_click
        cx = int(round(max(0.0, min(1000.0, nx)) * w / 1000.0))
        cy = int(round(max(0.0, min(1000.0, ny)) * h / 1000.0))
        r = 12
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(255, 55, 55), width=2)
        draw.line([(cx - r - 6, cy), (cx + r + 6, cy)], fill=(255, 55, 55), width=2)
        draw.line([(cx, cy - r - 6), (cx, cy + r + 6)], fill=(255, 55, 55), width=2)
        tag = f"({int(round(nx))},{int(round(ny))})"
        tx = min(w - 64, cx + 14)
        ty = max(24, cy - 16)
        draw.rectangle([tx - 2, ty - 1, tx + 58, ty + 13], fill=(150, 20, 20))
        draw.text((tx, ty), tag, fill=(255, 255, 255), font=font)

    return out


def capture_screen_b64(
    target_width: int = 1280,
    quality: int = 85,
    use_fixture: bool = False,
    step: int = 1,
    last_click: Optional[Tuple[float, float]] = None,
    draw_ruler: bool = True,
) -> Tuple[str, float, float, int, int]:
    """Capture primary display (or UI fixture), resize & JPEG-encode, return (data_url, cap_ms, enc_ms, w, h)."""
    t0 = time.perf_counter()
    if use_fixture:
        aspect_h = max(1, int(round(target_width * 9 / 16)))
        img, _ = generate_ui_fixture(target_width, aspect_h, dark_mode_on=(step > 1), frame_idx=step)
        cap_ms = (time.perf_counter() - t0) * 1000.0
    elif IS_MAC:
        tmp_path = os.path.join(tempfile.gettempdir(), f"freefall_cap_{os.getpid()}.jpg")
        subprocess.run(
            ["screencapture", "-x", "-m", "-t", "jpg", tmp_path],
            check=True,
            timeout=2.5,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        with Image.open(tmp_path) as raw_img:
            img = raw_img.convert("RGB")
        cap_ms = (time.perf_counter() - t0) * 1000.0
    else:
        import mss

        with mss.MSS() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            shot = sct.grab(mon)
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        cap_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    if img.width != target_width:
        new_h = max(1, int(round(img.height * (target_width / img.width))))
        resized = img.resize((target_width, new_h), Image.Resampling.LANCZOS)
    else:
        resized = img

    annotated = draw_vlm_aids(resized, last_click=last_click, draw_ruler=draw_ruler)
    buf = io.BytesIO()
    annotated.save(buf, format="JPEG", quality=quality)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    enc_ms = (time.perf_counter() - t1) * 1000.0
    return f"data:image/jpeg;base64,{b64}", cap_ms, enc_ms, annotated.width, annotated.height


def norm_to_logical(nx: float, ny: float, screen_w: float, screen_h: float) -> Tuple[float, float]:
    if 0.0 <= nx <= 1.0 and 0.0 <= ny <= 1.0 and (nx > 0.0 or ny > 0.0):
        nx *= 1000.0
        ny *= 1000.0
    px = max(0.0, min(screen_w - 1.0, (nx / 1000.0) * screen_w))
    py = max(0.0, min(screen_h - 1.0, (ny / 1000.0) * screen_h))
    return px, py


# --- Win32 SendInput structs & helpers ---
if IS_WIN:
    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", ctypes.c_long),
            ("dy", ctypes.c_long),
            ("mouseData", ctypes.c_ulong),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", ctypes.c_ushort),
            ("wScan", ctypes.c_ushort),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", ctypes.c_ulong), ("wParamL", ctypes.c_ushort), ("wParamH", ctypes.c_ushort)]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_ulong), ("union", _INPUT_UNION)]

    def _win_send_inputs(items: List[_INPUT]) -> None:
        arr = (_INPUT * len(items))(*items)
        ctypes.windll.user32.SendInput(len(items), arr, ctypes.sizeof(_INPUT))

    def _win_abs_coords(px: float, py: float, screen_w: float, screen_h: float) -> Tuple[int, int]:
        ax = int(round((px / max(1.0, screen_w - 1.0)) * 65535.0))
        ay = int(round((py / max(1.0, screen_h - 1.0)) * 65535.0))
        return max(0, min(65535, ax)), max(0, min(65535, ay))


def _mouse_click(x: float, y: float, screen_w: float, screen_h: float, button: str = "left", clicks: int = 1) -> None:
    if IS_MAC:
        if button == "right":
            down_type, up_type, btn = Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight
        else:
            down_type, up_type, btn = Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft

        move = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x, y), btn)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, move)
        time.sleep(0.01)

        for click_state in range(1, clicks + 1):
            ev_down = Quartz.CGEventCreateMouseEvent(None, down_type, (x, y), btn)
            Quartz.CGEventSetIntegerValueField(ev_down, Quartz.kCGMouseEventClickState, click_state)
            ev_up = Quartz.CGEventCreateMouseEvent(None, up_type, (x, y), btn)
            Quartz.CGEventSetIntegerValueField(ev_up, Quartz.kCGMouseEventClickState, click_state)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_down)
            time.sleep(0.015)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_up)
            time.sleep(0.02)
        return

    if IS_WIN:
        ax, ay = _win_abs_coords(x, y, screen_w, screen_h)
        move_flags = 0x0001 | 0x8000  # MOVE | ABSOLUTE
        down_flag = 0x0008 if button == "right" else 0x0002
        up_flag = 0x0010 if button == "right" else 0x0004
        _win_send_inputs([_INPUT(type=0, union=_INPUT_UNION(mi=_MOUSEINPUT(dx=ax, dy=ay, dwFlags=move_flags)))])
        time.sleep(0.01)
        for _ in range(clicks):
            _win_send_inputs([
                _INPUT(type=0, union=_INPUT_UNION(mi=_MOUSEINPUT(dx=ax, dy=ay, dwFlags=down_flag | 0x8000))),
                _INPUT(type=0, union=_INPUT_UNION(mi=_MOUSEINPUT(dx=ax, dy=ay, dwFlags=up_flag | 0x8000))),
            ])
            time.sleep(0.025)


def _mouse_drag(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    screen_w: float,
    screen_h: float,
    steps: int = 16,
) -> None:
    """Smoothly press, drag, and release the left mouse button from (x1, y1) to (x2, y2)."""
    if IS_MAC:
        btn = Quartz.kCGMouseButtonLeft
        move = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x1, y1), btn)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, move)
        time.sleep(0.02)
        down = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDown, (x1, y1), btn)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
        time.sleep(0.03)
        for i in range(1, steps + 1):
            t = i / float(steps)
            cx = x1 + (x2 - x1) * t
            cy = y1 + (y2 - y1) * t
            drag = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDragged, (cx, cy), btn)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, drag)
            time.sleep(0.012)
        up = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseUp, (x2, y2), btn)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)
        time.sleep(0.02)
        return

    if IS_WIN:
        ax1, ay1 = _win_abs_coords(x1, y1, screen_w, screen_h)
        move_flags = 0x0001 | 0x8000  # MOVE | ABSOLUTE
        _win_send_inputs([_INPUT(type=0, union=_INPUT_UNION(mi=_MOUSEINPUT(dx=ax1, dy=ay1, dwFlags=move_flags)))])
        time.sleep(0.02)
        _win_send_inputs([_INPUT(type=0, union=_INPUT_UNION(mi=_MOUSEINPUT(dx=ax1, dy=ay1, dwFlags=0x0002 | 0x8000)))])
        time.sleep(0.03)
        for i in range(1, steps + 1):
            t = i / float(steps)
            cx = x1 + (x2 - x1) * t
            cy = y1 + (y2 - y1) * t
            ax, ay = _win_abs_coords(cx, cy, screen_w, screen_h)
            _win_send_inputs([_INPUT(type=0, union=_INPUT_UNION(mi=_MOUSEINPUT(dx=ax, dy=ay, dwFlags=move_flags)))])
            time.sleep(0.012)
        ax2, ay2 = _win_abs_coords(x2, y2, screen_w, screen_h)
        _win_send_inputs([_INPUT(type=0, union=_INPUT_UNION(mi=_MOUSEINPUT(dx=ax2, dy=ay2, dwFlags=0x0004 | 0x8000)))])
        time.sleep(0.02)


def _press_return() -> None:
    if IS_MAC:
        ev_down = Quartz.CGEventCreateKeyboardEvent(None, 36, True)
        ev_up = Quartz.CGEventCreateKeyboardEvent(None, 36, False)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_down)
        time.sleep(0.015)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_up)
        time.sleep(0.01)
    elif IS_WIN:
        _win_send_inputs([
            _INPUT(type=1, union=_INPUT_UNION(ki=_KEYBDINPUT(wVk=0x0D, dwFlags=0))),
            _INPUT(type=1, union=_INPUT_UNION(ki=_KEYBDINPUT(wVk=0x0D, dwFlags=0x0002))),
        ])


def _paste_segment_mac(seg: str) -> None:
    if not seg:
        return
    subprocess.run(["pbcopy"], input=seg.encode("utf-8"), check=False)
    time.sleep(0.025)
    _hotkey(["cmd", "v"])
    time.sleep(0.025)


def _type_text(text: str) -> None:
    clean = sanitize_text(text)
    if not clean:
        return

    if IS_MAC:
        if any(ord(ch) > 127 for ch in clean):
            lines = clean.split("\n")
            for idx, seg in enumerate(lines):
                if seg:
                    _paste_segment_mac(seg)
                if idx < len(lines) - 1:
                    _press_return()
            return
        for ch in clean:
            if ch == "\n":
                _press_return()
                continue
            ev_down = Quartz.CGEventCreateKeyboardEvent(None, 0, True)
            Quartz.CGEventKeyboardSetUnicodeString(ev_down, len(ch), ch)
            ev_up = Quartz.CGEventCreateKeyboardEvent(None, 0, False)
            Quartz.CGEventKeyboardSetUnicodeString(ev_up, len(ch), ch)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_down)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_up)
            time.sleep(0.008)
        return

    if IS_WIN:
        for ch in clean:
            if ch == "\n":
                _press_return()
                continue
            utf16 = ch.encode("utf-16-le")
            for i in range(0, len(utf16), 2):
                code_unit = int.from_bytes(utf16[i : i + 2], "little")
                _win_send_inputs([
                    _INPUT(type=1, union=_INPUT_UNION(ki=_KEYBDINPUT(wScan=code_unit, dwFlags=0x0004))),
                    _INPUT(type=1, union=_INPUT_UNION(ki=_KEYBDINPUT(wScan=code_unit, dwFlags=0x0004 | 0x0002))),
                ])
            time.sleep(0.004)


def _hotkey(keys: List[str]) -> None:
    if IS_MAC:
        mod_flags = {
            "cmd": Quartz.kCGEventFlagMaskCommand,
            "command": Quartz.kCGEventFlagMaskCommand,
            "ctrl": Quartz.kCGEventFlagMaskControl,
            "control": Quartz.kCGEventFlagMaskControl,
            "alt": Quartz.kCGEventFlagMaskAlternate,
            "option": Quartz.kCGEventFlagMaskAlternate,
            "shift": Quartz.kCGEventFlagMaskShift,
        }
        flags = 0
        main_key: Optional[int] = None
        for k in keys:
            kl = k.lower()
            if kl in mod_flags:
                flags |= mod_flags[kl]
            elif kl in MAC_KEYCODE_MAP:
                main_key = MAC_KEYCODE_MAP[kl]
        if main_key is None:
            return
        ev_down = Quartz.CGEventCreateKeyboardEvent(None, main_key, True)
        Quartz.CGEventSetFlags(ev_down, flags)
        ev_up = Quartz.CGEventCreateKeyboardEvent(None, main_key, False)
        Quartz.CGEventSetFlags(ev_up, flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_down)
        time.sleep(0.015)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_up)
        return

    if IS_WIN:
        vks = [WIN_VK_MAP[k.lower()] for k in keys if k.lower() in WIN_VK_MAP]
        if not vks:
            return
        downs = [_INPUT(type=1, union=_INPUT_UNION(ki=_KEYBDINPUT(wVk=vk, dwFlags=0))) for vk in vks]
        ups = [_INPUT(type=1, union=_INPUT_UNION(ki=_KEYBDINPUT(wVk=vk, dwFlags=0x0002))) for vk in reversed(vks)]
        _win_send_inputs(downs + ups)


def execute_action(act: Dict[str, Any], screen_w: float, screen_h: float) -> Optional[Tuple[float, float]]:
    """Execute a parsed action on the current OS and return new cursor position if moved."""
    kind = act.get("action")
    if kind in ("click", "double_click", "right_click"):
        px, py = norm_to_logical(float(act.get("x", 500)), float(act.get("y", 500)), screen_w, screen_h)
        if kind == "click":
            _mouse_click(px, py, screen_w, screen_h, button="left", clicks=1)
        elif kind == "double_click":
            _mouse_click(px, py, screen_w, screen_h, button="left", clicks=2)
        else:
            _mouse_click(px, py, screen_w, screen_h, button="right", clicks=1)
        return (px, py)
    elif kind == "drag":
        px1, py1 = norm_to_logical(float(act["x"]), float(act["y"]), screen_w, screen_h)
        px2, py2 = norm_to_logical(float(act["to_x"]), float(act["to_y"]), screen_w, screen_h)
        _mouse_drag(px1, py1, px2, py2, screen_w, screen_h)
        return (px2, py2)
    elif kind == "type":
        _type_text(str(act.get("text", "")))
    elif kind == "hotkey":
        _hotkey(list(act.get("keys") or []))
    elif kind == "open_app":
        open_app(str(act.get("name", "")))
    elif kind == "move_window":
        move_window_win(str(act.get("name", "")), str(act.get("position", "center")))
    elif kind == "scroll":
        px, py = norm_to_logical(float(act.get("x", 500)), float(act.get("y", 500)), screen_w, screen_h)
        dy = int(act.get("dy", -5))
        if IS_MAC:
            move = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (px, py), Quartz.kCGMouseButtonLeft)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, move)
            ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 1, dy)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        elif IS_WIN:
            ax, ay = _win_abs_coords(px, py, screen_w, screen_h)
            _win_send_inputs([
                _INPUT(type=0, union=_INPUT_UNION(mi=_MOUSEINPUT(dx=ax, dy=ay, dwFlags=0x0001 | 0x8000))),
                _INPUT(type=0, union=_INPUT_UNION(mi=_MOUSEINPUT(dx=ax, dy=ay, mouseData=ctypes.c_ulong(dy * 120).value, dwFlags=0x0800))),
            ])
        return (px, py)
    elif kind == "wait":
        time.sleep(min(1.5, max(0.05, float(act.get("ms", 250)) / 1000.0)))
    return None


def get_tts_command(text: str) -> Optional[List[str]]:
    """Return a cross-platform subprocess argv to speak `text` aloud."""
    cleaned = sanitize_text(text).strip()
    if not cleaned:
        return None
    if IS_MAC:
        return ["say", "-r", "205", cleaned]
    if IS_WIN:
        ps_script = (
            "Add-Type -AssemblyName System.Speech;"
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            "$s.Rate=2;"
            f"$s.Speak([System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{base64.b64encode(cleaned.encode('utf-8')).decode('ascii')}')));"
        )
        encoded = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
        return ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-EncodedCommand", encoded]
    return None
