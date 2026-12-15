"""Real-time async computer-use agent loop for Freefall."""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import httpx

from backend.config import load_config
from backend.platform_control import (
    capture_screen_b64,
    capture_zoom_crop_b64,
    execute_action,
    get_installed_apps_hint,
    get_logical_screen_size,
    get_narrow_window_at,
    get_open_windows_summary,
    get_tts_command,
    sanitize_text,
    user_moved_mouse,
)

OS_NAME = "Windows" if sys.platform == "win32" else "macOS"
HOTKEY_EXAMPLE = '["win"]' if sys.platform == "win32" else '["cmd","space"]'
MOD_KEY = "ctrl" if sys.platform == "win32" else "cmd"
APP_EXAMPLE = "Notepad" if sys.platform == "win32" else "Messages"
DOCK_NAME = "Taskbar" if sys.platform == "win32" else "Dock"

ACT_SYSTEM_PROMPT = f"""You are Freefall, a real-time {OS_NAME} computer-use agent.
Look at the current screenshot and execute the user's request step by step.
Coordinate guide: output ONLY a single-line JSON object using normalized [0..1000] coordinates where (0,0) is top-left and (1000,1000) is bottom-right. If a red crosshair with (x,y) appears, that marks where your previous click landed—use it to self-correct if you missed.
Allowed actions:
- {{"action":"open_app","name":"{APP_EXAMPLE}"}}
- {{"action":"open_url","url":"https://youtube.com","browser":"edge"}}
- {{"action":"move_window","name":"Edge","position":"center"}}
- {{"action":"close_window","name":"Notepad"}}
- {{"action":"click","x":500,"y":300}}
- {{"action":"double_click","x":500,"y":300}}
- {{"action":"right_click","x":500,"y":300}}
- {{"action":"drag","x":800,"y":18,"to_x":500,"to_y":18}}
- {{"action":"type","text":"hello"}}
- {{"action":"hotkey","keys":{HOTKEY_EXAMPLE}}}
- {{"action":"scroll","x":500,"y":500,"dy":-5}}
- {{"action":"point","x":500,"y":300,"label":"Click here","say":"short guidance"}}
- {{"action":"wait","ms":250}}
- {{"action":"ignore"}}
- {{"action":"done","reason":"completed","say":"brief confirmation"}}
Tips:
- Use the "Open windows" list (when provided) to know exact window locations (e.g., Microsoft Edge vs Google Chrome) before clicking or switching apps.
- Always use {{"action":"open_app","name":"..."}} to open or focus local {OS_NAME} apps (including installed/pinned desktop apps) instead of clicking taskbar icons or opening a website for a desktop app.
- To open or navigate to a specific website or URL (only when the user asks for a website/URL, NOT a local installed app), use {{"action":"open_url","url":"https://...","browser":"edge"}} directly in one step instead of clicking the address bar.
- To scroll once ("scroll down" / "scroll up"), emit one {{"action":"scroll",...}} and then emit {{"action":"done",...}} on the next step unless you are searching for something specific further down the page.
- To move, center, snap, maximize, or minimize a window, ALWAYS use {{"action":"move_window","name":"Edge","position":"center"}} (positions: "center", "left", "right", "maximize", "minimize") instead of dragging.
- To close an entire application window, use {{"action":"close_window","name":"Notepad"}}.
- After clicking a text box, search field, or email body ONCE, immediately emit {{"action":"type","text":"..."}} on the next step—empty text fields look unchanged when focused, so do NOT click them twice.
- In email compose (like Gmail): type the recipient ending with enter, click the message body once, type the body text, then click Send or use hotkey ["{MOD_KEY}","enter"].
- In hands-free mode, if the transcript is casual background chatter or not a computer request, emit {{"action":"ignore"}}.
- To type and submit, end text with "\\n" ({{"action":"type","text":"Calculator\\n"}}) or follow with {{"action":"hotkey","keys":["enter"]}}.
- As soon as the goal is visibly achieved, immediately emit {{"action":"done",...}} instead of repeating actions.
Output ONLY valid single-line JSON. No markdown, no extra text."""

GUIDE_SYSTEM_PROMPT = f"""You are Freefall in GUIDE mode on {OS_NAME}. Do NOT take control; instead show the user where to look or click and answer concisely.
Output ONLY a single-line JSON object using normalized [0..1000] coordinates (see top/left 0..1000 rulers):
- {{"action":"point","x":500,"y":300,"label":"Short label","say":"One sentence answer"}}
- {{"action":"ignore"}}
- {{"action":"done","reason":"answered","say":"One sentence answer"}}
Output ONLY valid single-line JSON. No markdown, no extra text."""

EmitFn = Callable[[Dict[str, Any]], Awaitable[None]]


def _default_capture_width() -> int:
    """Choose a sharp default capture width (2560px on ultrawide displays so vertical text stays ~720p)."""
    try:
        sw, sh = get_logical_screen_size()
        if sh > 0 and (sw / sh) >= 2.2:
            return 2560
    except Exception:
        pass
    return 1280


@dataclass
class AgentConfig:
    url: str = "http://localhost:8000/v1"
    model: str = "qwen4-35b-a3b"
    api_key: str = ""
    mode: str = "act"  # act | guide | dry-run
    width: int = field(default_factory=_default_capture_width)
    quality: int = 80
    max_frames: int = 2
    max_steps: int = 15
    settle_ms: int = 220
    draw_ruler: bool = False
    voice_reply: bool = True
    presets: List[Dict[str, str]] = field(default_factory=list)


ACTION_ALIASES: Dict[str, str] = {
    "left_click": "click",
    "single_click": "click",
    "tap": "click",
    "press": "click",
    "dblclick": "double_click",
    "dbl_click": "double_click",
    "rclick": "right_click",
    "type_text": "type",
    "write": "type",
    "input": "type",
    "key": "hotkey",
    "keys": "hotkey",
    "shortcut": "hotkey",
    "keypress": "hotkey",
    "open": "open_app",
    "launch": "open_app",
    "launch_app": "open_app",
    "drag_and_drop": "drag",
    "snap_window": "move_window",
    "center_window": "move_window",
    "navigate": "open_url",
    "goto": "open_url",
    "go_to": "open_url",
    "open_website": "open_url",
    "close_app": "close_window",
    "quit_app": "close_window",
}


def _norm_coord_pair(rx: Any, ry: Any) -> Optional[Tuple[float, float]]:
    try:
        nx = float(rx)
        ny = float(ry)
        if 0.0 <= nx <= 1.0 and 0.0 <= ny <= 1.0 and (nx > 0.0 or ny > 0.0):
            nx *= 1000.0
            ny *= 1000.0
        return round(nx, 1), round(ny, 1)
    except Exception:
        return None


def _normalize_action(obj: Dict[str, Any]) -> Dict[str, Any]:
    act_raw = str(obj.get("action") or "").strip().lower()
    obj["action"] = ACTION_ALIASES.get(act_raw, act_raw)

    if obj["action"] == "hotkey":
        raw_keys = obj.get("keys") or obj.get("key") or []
        if isinstance(raw_keys, str):
            raw_keys = [k.strip() for k in re.split(r"[+\s]+", raw_keys) if k.strip()]
        elif isinstance(raw_keys, list) and len(raw_keys) == 1 and isinstance(raw_keys[0], str) and "+" in raw_keys[0]:
            raw_keys = [k.strip() for k in raw_keys[0].split("+") if k.strip()]
        obj["keys"] = [str(k).strip() for k in raw_keys]

    if obj["action"] == "drag":
        if ("x" not in obj or "y" not in obj) and isinstance(obj.get("from"), dict):
            obj["x"], obj["y"] = obj["from"].get("x"), obj["from"].get("y")
        if "to_x" not in obj or "to_y" not in obj:
            to_val = obj.get("to")
            if isinstance(to_val, dict):
                obj["to_x"], obj["to_y"] = to_val.get("x"), to_val.get("y")
            elif isinstance(to_val, (list, tuple)) and len(to_val) == 2:
                obj["to_x"], obj["to_y"] = to_val[0], to_val[1]
            elif "x2" in obj and "y2" in obj:
                obj["to_x"], obj["to_y"] = obj["x2"], obj["y2"]
            elif "end_x" in obj and "end_y" in obj:
                obj["to_x"], obj["to_y"] = obj["end_x"], obj["end_y"]
        if "to_x" in obj and "to_y" in obj:
            pair = _norm_coord_pair(obj["to_x"], obj["to_y"])
            if pair is not None:
                obj["to_x"], obj["to_y"] = pair

    if "x" in obj and "y" in obj:
        pair = _norm_coord_pair(obj["x"], obj["y"])
        if pair is not None:
            obj["x"], obj["y"] = pair

    if "text" in obj and isinstance(obj["text"], str):
        obj["text"] = sanitize_text(obj["text"])
    if "say" in obj and isinstance(obj["say"], str):
        obj["say"] = sanitize_text(obj["say"])
    if "reason" in obj and isinstance(obj["reason"], str):
        obj["reason"] = sanitize_text(obj["reason"])
    return obj


def _parse_action(raw: str) -> Dict[str, Any]:
    cleaned = sanitize_text(raw).strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```$", "", cleaned).strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict) and "action" in obj:
            return _normalize_action(obj)
    except Exception:
        pass
    m = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if m:
        candidate = m.group(0)
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict) and "action" in obj:
                return _normalize_action(obj)
        except Exception:
            # Repair minor missing quotes around keys (e.g. `, y":289`)
            repaired = re.sub(r'([{,]\s*)([a-zA-Z_]+)"\s*:', r'\1"\2":', candidate)
            repaired = re.sub(r'([{,]\s*)([a-zA-Z_]+)\s*:', r'\1"\2":', repaired)
            try:
                obj = json.loads(repaired)
                if isinstance(obj, dict) and "action" in obj:
                    return _normalize_action(obj)
            except Exception:
                pass
    m_x = re.search(r'"?x"?\s*:\s*([0-9]+(?:\.[0-9]+)?)', cleaned)
    m_y = re.search(r'"?y"?\s*:\s*([0-9]+(?:\.[0-9]+)?)', cleaned)
    if m_x and m_y:
        return _normalize_action({"action": "click", "x": float(m_x.group(1)), "y": float(m_y.group(1))})
    return {"action": "wait", "ms": 250, "raw": cleaned}


def _prune_frame_window(turns: List[Dict[str, Any]], max_frames: int) -> List[Dict[str, Any]]:
    cap = max(1, min(4, max_frames))
    image_indices = [i for i, m in enumerate(turns) if m["role"] == "user" and isinstance(m["content"], list)]
    to_strip = set(image_indices[:-cap]) if len(image_indices) > cap else set()
    pruned: List[Dict[str, Any]] = []
    for i, m in enumerate(turns):
        if i in to_strip:
            text_parts = [p["text"] for p in m["content"] if p.get("type") == "text"]
            pruned.append({"role": "user", "content": " ".join(text_parts) + " [older frame omitted]"})
        else:
            pruned.append(m)
    return pruned


class FreefallAgent:
    """Manages an interruptible, real-time Freefall session over a persistent HTTP client."""

    def __init__(self, emit: EmitFn) -> None:
        self.emit = emit
        loaded = load_config()
        self.config = AgentConfig(
            url=loaded["url"],
            model=loaded["model"],
            api_key=loaded.get("api_key", ""),
            presets=loaded.get("presets", []),
        )
        self._client = httpx.AsyncClient(
            http2=False,
            timeout=httpx.Timeout(connect=5.0, read=15.0, write=10.0, pool=5.0),
        )
        self._task: Optional[asyncio.Task[None]] = None
        self._speech_task: Optional[asyncio.Task[None]] = None
        self._speech_proc: Optional[asyncio.subprocess.Process] = None
        self._installed_apps_hint: str = get_installed_apps_hint()
        self._turns: List[Dict[str, Any]] = []
        self._recent_context: List[str] = []
        self._current_goal: str = ""

    async def close(self) -> None:
        await self.stop(reason="shutdown")
        await self._client.aclose()

    async def stop_speaking(self) -> None:
        if self._speech_task is not None and not self._speech_task.done():
            self._speech_task.cancel()
            try:
                await self._speech_task
            except asyncio.CancelledError:
                pass
        self._speech_task = None
        if self._speech_proc is not None and self._speech_proc.returncode is None:
            try:
                self._speech_proc.terminate()
            except Exception:
                pass
        self._speech_proc = None

    async def _speak(self, text: str) -> None:
        cmd = get_tts_command(text)
        if not cmd:
            return
        await self.stop_speaking()

        async def _runner() -> None:
            await self.emit({"type": "speaking", "active": True})
            try:
                self._speech_proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await self._speech_proc.wait()
            except asyncio.CancelledError:
                if self._speech_proc is not None and self._speech_proc.returncode is None:
                    try:
                        self._speech_proc.terminate()
                    except Exception:
                        pass
                raise
            finally:
                self._speech_proc = None
                await self.emit({"type": "speaking", "active": False})

        self._speech_task = asyncio.create_task(_runner())

    def update_config(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        endpoint_changed = False
        if "url" in patch and isinstance(patch["url"], str):
            new_url = patch["url"].strip()
            if new_url and new_url != self.config.url:
                self.config.url = new_url
                endpoint_changed = True
        if "model" in patch and isinstance(patch["model"], str):
            new_model = patch["model"].strip()
            if new_model and new_model != self.config.model:
                self.config.model = new_model
                endpoint_changed = True
        if "api_key" in patch and isinstance(patch["api_key"], str):
            self.config.api_key = patch["api_key"].strip()
        if endpoint_changed:
            self._turns.clear()
        if "mode" in patch and patch["mode"] in ("act", "guide", "dry-run"):
            self.config.mode = patch["mode"]
        if "width" in patch:
            self.config.width = max(480, min(2880, int(patch["width"])))
        if "quality" in patch:
            self.config.quality = max(40, min(95, int(patch["quality"])))
        if "max_frames" in patch:
            self.config.max_frames = max(1, min(4, int(patch["max_frames"])))
        if "max_steps" in patch:
            self.config.max_steps = max(1, min(30, int(patch["max_steps"])))
        if "settle_ms" in patch:
            self.config.settle_ms = max(0, min(2000, int(patch["settle_ms"])))
        if "voice_reply" in patch:
            self.config.voice_reply = bool(patch["voice_reply"])
        return self.config.__dict__.copy()

    async def stop(self, reason: str = "stopped") -> None:
        await self.stop_speaking()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        await self.emit({"type": "overlay", "kind": "clear", "active": False})
        await self.emit({"type": "state", "state": "idle", "reason": reason})

    async def start_or_redirect(self, goal: str, use_fixture: bool = False) -> None:
        """Start a new task or immediately interrupt and redirect the active loop."""
        goal = sanitize_text(goal).strip()
        if not goal:
            return
        was_running = self._task is not None and not self._task.done()
        if was_running:
            await self.stop(reason="interrupted")
            await self.emit({"type": "log", "level": "info", "message": f"Redirected: {goal}"})
        else:
            # Fresh task from idle: clear stale history from previous tasks
            self._turns.clear()
        self._current_goal = goal
        self._task = asyncio.create_task(self._run_loop(goal, use_fixture=use_fixture))

    async def _stream_step(self, messages: List[Dict[str, Any]]) -> Tuple[str, float, float, int, float]:
        payload = {
            "model": self.config.model,
            "messages": messages,
            "max_tokens": 128,
            "temperature": 0.0,
            "stream": True,
            "stream_options": {"include_usage": True},
            "chat_template_kwargs": {"enable_thinking": False},
        }
        t_start = time.perf_counter()
        t_first: Optional[float] = None
        parts: List[str] = []
        out_tokens = 0
        chunks = 0

        headers: Dict[str, str] = {}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"

        async with self._client.stream(
            "POST",
            f"{self.config.url.rstrip('/')}/chat/completions",
            json=payload,
            headers=headers,
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data: "):
                    continue
                data_str = line[6:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                usage = chunk.get("usage")
                if usage:
                    out_tokens = int(usage.get("completion_tokens") or out_tokens)
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                c = delta.get("content")
                r = delta.get("reasoning_content") or delta.get("reasoning")
                if c or r:
                    if t_first is None:
                        t_first = time.perf_counter()
                    chunks += 1
                if c:
                    parts.append(c)

        t_end = time.perf_counter()
        total_ms = (t_end - t_start) * 1000.0
        ttft_ms = ((t_first - t_start) * 1000.0) if t_first else total_ms
        decode_ms = max(0.1, total_ms - ttft_ms)
        eff_tokens = out_tokens if out_tokens > 0 else chunks
        tps = ((eff_tokens - 1) / (decode_ms / 1000.0)) if eff_tokens > 1 else (eff_tokens / (total_ms / 1000.0))
        return "".join(parts).strip(), ttft_ms, total_ms, eff_tokens, tps

    async def _refine_click_with_zoom(
        self,
        goal: str,
        nx: float,
        ny: float,
        bounds_norm: Optional[Tuple[float, float, float, float]] = None,
        mark_center: bool = True,
        step_context: str = "",
    ) -> Optional[Tuple[float, float]]:
        """Capture a native-res zoomed crop around (nx, ny) or a narrow window and refine click coords."""
        try:
            crop_url, (cx1, cy1, cx2, cy2) = await asyncio.to_thread(
                capture_zoom_crop_b64,
                nx,
                ny,
                120.0,
                200.0,
                1024,
                self.config.quality,
                mark_center,
                bounds_norm,
            )
            zoom_prompt = (
                f"You are Freefall in ZOOM PRECISION mode on {OS_NAME}. "
                "This image is a crisp native-resolution zoomed view of the target window/region. "
                "Output ONLY single-line JSON {\"action\":\"click\",\"x\":500,\"y\":500} in normalized [0..1000] coordinates of THIS zoomed image "
                "(0,0 is top-left of this crop, 1000,1000 is bottom-right of this crop) targeting the exact next button/control to click."
            )
            msgs = [
                {"role": "system", "content": zoom_prompt},
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": crop_url}},
                        {"type": "text", "text": f"Zoomed view. User command: {goal}{step_context}"},
                    ],
                },
            ]
            raw, _, _, _, _ = await self._stream_step(msgs)
            zact = _parse_action(raw)
            if "x" in zact and "y" in zact:
                zx, zy = float(zact["x"]), float(zact["y"])
                rx = round(cx1 + (zx / 1000.0) * (cx2 - cx1), 1)
                ry = round(cy1 + (zy / 1000.0) * (cy2 - cy1), 1)
                return rx, ry
        except Exception:
            pass
        return None

    async def _run_loop(self, goal: str, use_fixture: bool = False) -> None:
        last_agent_cursor: Optional[Tuple[float, float]] = None
        last_click_norm: Optional[Tuple[float, float]] = None
        repeat_hint = ""
        typed_texts: set[str] = set()
        seen_sys_actions: set[str] = set()
        recent_click_pts: List[Tuple[str, float, float]] = []
        same_click_streak = 0
        scroll_streak = 0
        open_app_streak = 0
        last_app_name = ""
        prose_retries = 0
        screen_w, screen_h = get_logical_screen_size()
        is_ultrawide = screen_h > 0 and (screen_w / screen_h) >= 2.2
        sys_prompt = GUIDE_SYSTEM_PROMPT if self.config.mode == "guide" else ACT_SYSTEM_PROMPT
        if self.config.mode != "guide" and self._installed_apps_hint and not use_fixture:
            sys_prompt = f"{sys_prompt}\nInstalled local apps on this PC (use open_app, NOT open_url): {self._installed_apps_hint}"
        max_steps = 1 if self.config.mode == "guide" else self.config.max_steps

        try:
            for step in range(1, max_steps + 1):
                if self.config.mode == "act" and not use_fixture:
                    moved, dist = user_moved_mouse(last_agent_cursor, threshold_px=30.0)
                    if moved:
                        await self.emit({
                            "type": "log",
                            "level": "warn",
                            "message": f"User mouse override ({dist:.0f} px) — stopped safely.",
                        })
                        break

                await self.emit({"type": "state", "state": "thinking", "label": "Thinking", "step": step, "goal": goal})
                data_url, cap_ms, enc_ms, _, _ = await asyncio.to_thread(
                    capture_screen_b64,
                    self.config.width,
                    self.config.quality,
                    use_fixture,
                    step,
                    last_click_norm,
                    self.config.draw_ruler,
                )

                win_ctx = ""
                if not use_fixture:
                    win_summary = await asyncio.to_thread(get_open_windows_summary)
                    if win_summary:
                        win_ctx = "\n" + win_summary

                ctx_note = ""
                if step == 1 and self._recent_context:
                    ctx_note = " Recent context: " + " | ".join(self._recent_context[-2:])

                self._turns.append({
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": data_url}},
                        {"type": "text", "text": f"Step {step}. User command: {goal}{ctx_note}{repeat_hint}{win_ctx}"},
                    ],
                })
                repeat_hint = ""
                # Bound total text history so context stays snappy
                if len(self._turns) > 16:
                    self._turns = self._turns[-16:]

                windowed = _prune_frame_window(self._turns, self.config.max_frames)
                messages = [{"role": "system", "content": sys_prompt}, *windowed]

                raw, ttft_ms, srv_ms, out_toks, decode_tps = await self._stream_step(messages)
                act = _parse_action(raw)
                self._turns.append({"role": "assistant", "content": sanitize_text(raw) or json.dumps(act)})

                e2e_ms = cap_ms + enc_ms + srv_ms
                cpm = 60000.0 / e2e_ms if e2e_ms > 0 else 0.0

                await self.emit({
                    "type": "telemetry",
                    "step": step,
                    "cap_ms": round(cap_ms, 1),
                    "enc_ms": round(enc_ms, 1),
                    "ttft_ms": round(ttft_ms, 1),
                    "srv_ms": round(srv_ms, 1),
                    "total_ms": round(e2e_ms, 1),
                    "clicks_per_min": round(cpm, 1),
                    "out_tokens": out_toks,
                    "decode_tps": round(decode_tps, 1),
                })
                await self.emit({"type": "action", "step": step, "action": act, "mode": self.config.mode})

                if "raw" in act:
                    prose_retries += 1
                    if prose_retries >= 2:
                        await self.emit({"type": "log", "level": "warn", "message": "Stopped after repeated non-JSON output."})
                        break
                    repeat_hint = " Output ONLY valid single-line JSON, no explanation."
                    continue
                prose_retries = 0

                kind = act.get("action")
                if kind == "ignore":
                    await self.emit({"type": "log", "level": "info", "message": "Ignored non-command chatter."})
                    break

                if kind == "drag":
                    has_coords = all(
                        isinstance(act.get(k), (int, float))
                        for k in ("x", "y", "to_x", "to_y")
                    )
                    if not has_coords:
                        repeat_hint = (
                            ' Invalid drag format: provide numeric 0..1000 coordinates x, y, to_x, to_y, '
                            'e.g. {"action":"drag","x":800,"y":18,"to_x":500,"to_y":18}.'
                        )
                        continue

                if kind == "type":
                    norm_txt = re.sub(r"\s+", " ", str(act.get("text") or "").strip())
                    if norm_txt and norm_txt in typed_texts:
                        await self.emit({"type": "log", "level": "warn", "message": "Blocked duplicate message typing — stopping."})
                        break
                    if norm_txt:
                        typed_texts.add(norm_txt)

                if kind == "open_app":
                    app_name = str(act.get("name") or "").strip()
                    if app_name.lower() == last_app_name and last_app_name:
                        open_app_streak += 1
                    else:
                        open_app_streak = 0
                        last_app_name = app_name.lower()
                    if open_app_streak >= 1:
                        await asyncio.sleep(0.4)
                        await self.emit({"type": "log", "level": "info", "message": f"Focused {app_name}."})
                        break
                    await self.emit({
                        "type": "overlay",
                        "kind": "pulse",
                        "label": f"Opening {app_name}…",
                        "active": self.config.mode == "act",
                    })
                    await self.emit({"type": "state", "state": "acting", "label": f"Opening {app_name}", "step": step, "goal": goal})
                    await self.emit({"type": "log", "level": "info", "message": f"Opening {app_name}…"})
                    self._recent_context = (self._recent_context + [f"{goal} -> opened {app_name}"])[-2:]
                    last_click_norm = None
                    same_click_streak = 0
                elif kind == "open_url":
                    target_url = str(act.get("url") or "").strip()
                    browser_name = str(act.get("browser") or "").strip()
                    sig = f"open_url:{target_url.lower()}:{browser_name.lower()}"
                    if sig in seen_sys_actions:
                        await self.emit({"type": "log", "level": "info", "message": f"Opened {target_url}."})
                        break
                    seen_sys_actions.add(sig)
                    lbl = f"Opening {target_url}" if not browser_name else f"Opening {target_url} in {browser_name}"
                    await self.emit({"type": "overlay", "kind": "pulse", "label": lbl, "active": self.config.mode == "act"})
                    await self.emit({"type": "state", "state": "acting", "label": "Opening URL", "step": step, "goal": goal})
                    await self.emit({"type": "log", "level": "info", "message": lbl})
                    self._recent_context = (self._recent_context + [f"{goal} -> {lbl}"])[-2:]
                    last_click_norm = None
                    same_click_streak = 0
                elif kind == "close_window":
                    win_name = str(act.get("name") or "").strip()
                    sig = f"close_window:{win_name.lower()}"
                    if sig in seen_sys_actions:
                        await self.emit({"type": "log", "level": "info", "message": f"Closed {win_name}."})
                        break
                    seen_sys_actions.add(sig)
                    await self.emit({"type": "overlay", "kind": "pulse", "label": f"Closing {win_name}", "active": self.config.mode == "act"})
                    await self.emit({"type": "state", "state": "acting", "label": f"Closing {win_name}", "step": step, "goal": goal})
                    await self.emit({"type": "log", "level": "info", "message": f"Closing {win_name}…"})
                    self._recent_context = (self._recent_context + [f"{goal} -> closed {win_name}"])[-2:]
                    last_click_norm = None
                    same_click_streak = 0
                elif kind == "move_window":
                    win_name = str(act.get("name") or "").strip()
                    win_pos = str(act.get("position") or "center").strip()
                    sig = f"move_window:{win_name.lower()}:{win_pos.lower()}"
                    if sig in seen_sys_actions:
                        await self.emit({"type": "log", "level": "info", "message": f"Moved {win_name} ({win_pos})."})
                        break
                    seen_sys_actions.add(sig)
                    await self.emit({
                        "type": "overlay",
                        "kind": "pulse",
                        "label": f"Moving {win_name} -> {win_pos}",
                        "active": self.config.mode == "act",
                    })
                    await self.emit({"type": "state", "state": "acting", "label": f"Moving {win_name}", "step": step, "goal": goal})
                    await self.emit({"type": "log", "level": "info", "message": f"Moving {win_name} ({win_pos})…"})
                    self._recent_context = (self._recent_context + [f"{goal} -> moved {win_name} to {win_pos}"])[-2:]
                    last_click_norm = None
                    same_click_streak = 0
                elif "x" in act and "y" in act:
                    nx, ny = float(act["x"]), float(act["y"])
                    if kind == "scroll":
                        scroll_streak += 1
                        if scroll_streak >= 3:
                            await self.emit({"type": "log", "level": "info", "message": "Stopped after repeated scrolls."})
                            break
                        if scroll_streak >= 2:
                            repeat_hint = " Note: you have already scrolled twice. If the page moved or cannot scroll further, emit done now."
                        last_click_norm = None
                        same_click_streak = 0
                    elif kind in ("click", "double_click", "right_click", "drag"):
                        scroll_streak = 0
                        # Detect A-B-A-B 2-step alternating click loops
                        recent_click_pts.append((kind, nx, ny))
                        if len(recent_click_pts) >= 4:
                            a1, b1, a2, b2 = recent_click_pts[-4:]
                            if (
                                a1[0] == a2[0] and b1[0] == b2[0]
                                and abs(a1[1] - a2[1]) < 15.0 and abs(a1[2] - a2[2]) < 15.0
                                and abs(b1[1] - b2[1]) < 15.0 and abs(b1[2] - b2[2]) < 15.0
                            ):
                                await self.emit({"type": "log", "level": "warn", "message": "Stopped alternating click loop."})
                                break

                        if last_click_norm is not None and abs(nx - last_click_norm[0]) < 18.0 and abs(ny - last_click_norm[1]) < 18.0:
                            same_click_streak += 1
                            if same_click_streak >= 2:
                                await self.emit({"type": "log", "level": "warn", "message": f"Stopped after 3 identical {kind}s."})
                                break
                            # Adaptive two-stage zoom crop on missed click to nail small targets on ultrawide displays
                            if kind in ("click", "double_click", "right_click") and not use_fixture and self.config.mode == "act":
                                refined = await self._refine_click_with_zoom(goal, nx, ny, mark_center=True)
                                if refined is not None:
                                    nx, ny = refined
                                    act["x"], act["y"] = nx, ny
                                    await self.emit({"type": "log", "level": "info", "message": f"Zoom-refined click -> ({nx:.0f}, {ny:.0f})"})
                            repeat_hint = (
                                f" Note: you already performed {kind} at ({int(round(last_click_norm[0]))}, {int(round(last_click_norm[1]))}). "
                                "If that is a text box or message body, it is ALREADY focused—emit {\"action\":\"type\",\"text\":\"...\"} now instead of clicking again! "
                                "Otherwise check the red crosshair and adjust coordinates or use a different action (like hotkey or move_window)."
                            )
                        else:
                            same_click_streak = 0
                            # On ultrawide screens, auto-zoom clicks inside narrow windows (e.g. Calculator <22% width)
                            if is_ultrawide and kind in ("click", "double_click", "right_click") and not use_fixture and self.config.mode == "act":
                                narrow_bounds = await asyncio.to_thread(get_narrow_window_at, nx, ny, 220.0)
                                if narrow_bounds is not None:
                                    step_ctx = f" (Step {step}; previous actions already done: {step - 1})" if step > 1 else ""
                                    refined = await self._refine_click_with_zoom(
                                        goal,
                                        nx,
                                        ny,
                                        bounds_norm=narrow_bounds,
                                        mark_center=False,
                                        step_context=step_ctx,
                                    )
                                    if refined is not None:
                                        nx, ny = refined
                                        act["x"], act["y"] = nx, ny
                                        await self.emit({"type": "log", "level": "info", "message": f"Window-zoom click -> ({nx:.0f}, {ny:.0f})"})
                        last_click_norm = (nx, ny)
                    else:
                        scroll_streak = 0
                        last_click_norm = None
                        same_click_streak = 0
                    await self.emit({
                        "type": "overlay",
                        "kind": "point" if kind == "point" or self.config.mode != "act" else "click",
                        "x": nx,
                        "y": ny,
                        "label": act.get("label") or kind,
                        "active": self.config.mode == "act",
                    })
                else:
                    last_click_norm = None
                    same_click_streak = 0
                    await self.emit({"type": "overlay", "kind": "pulse", "active": self.config.mode == "act"})

                if kind == "done":
                    say_txt = sanitize_text(str(act.get("say") or act.get("reason") or "Done"))
                    self._recent_context = (self._recent_context + [f"{goal} -> {say_txt}"])[-2:]
                    if self.config.voice_reply and say_txt:
                        await self._speak(say_txt)
                    await self.emit({"type": "log", "level": "info", "message": f"Done: {say_txt}"})
                    break

                if kind == "point" or self.config.mode == "guide":
                    say_txt = sanitize_text(str(act.get("say") or act.get("label") or ""))
                    if say_txt:
                        self._recent_context = (self._recent_context + [f"{goal} -> {say_txt}"])[-2:]
                    if self.config.voice_reply and say_txt:
                        await self._speak(say_txt)
                    if self.config.mode == "guide":
                        break

                if self.config.mode == "act" and not use_fixture:
                    if kind not in ("open_app", "move_window", "open_url", "close_window"):
                        await self.emit({"type": "state", "state": "acting", "label": "Working", "step": step, "goal": goal})
                    new_pos = await asyncio.to_thread(execute_action, act, screen_w, screen_h)
                    if new_pos is not None:
                        last_agent_cursor = new_pos
                    if kind in ("open_app", "open_url"):
                        await asyncio.sleep(0.55)
                    elif self.config.settle_ms > 0:
                        await asyncio.sleep(self.config.settle_ms / 1000.0)
                elif self.config.mode == "dry-run":
                    await asyncio.sleep(0.25)

            await self.emit({"type": "overlay", "kind": "clear", "active": False})
            await self.emit({"type": "state", "state": "idle", "label": "Ready", "reason": "completed"})
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self.emit({"type": "error", "message": str(exc)})
            await self.emit({"type": "overlay", "kind": "clear", "active": False})
            await self.emit({"type": "state", "state": "idle", "reason": "error"})
