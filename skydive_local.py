"""Cross-platform CLI prototype for Freefall computer-use testing."""

from __future__ import annotations

import argparse
import base64
import ctypes
import io
import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import mss
from PIL import Image, ImageDraw

from backend.platform_control import check_accessibility_trusted, execute_action, get_logical_screen_size, get_mouse_pos
from ui_fixture import generate_ui_fixture

AGENT_SYSTEM_PROMPT = """You are a real-time desktop computer-use agent.
On each frame, output ONLY a single-line JSON action using normalized [0..1000] coordinates where (0,0) is top-left and (1000,1000) is bottom-right.
Allowed actions:
- {"action":"click","x":500,"y":300}
- {"action":"double_click","x":500,"y":300}
- {"action":"right_click","x":500,"y":300}
- {"action":"type","text":"hello"}
- {"action":"hotkey","keys":["cmd","space"]}
- {"action":"scroll","x":500,"y":500,"dy":-5}
- {"action":"wait","ms":250}
- {"action":"done","reason":"completed"}
Output ONLY valid single-line JSON. No markdown, no extra text."""


def capture_screen(sct: Optional[mss.MSS], target_width: int, quality: int, use_fixture: bool, step: int) -> Tuple[Image.Image, str, float, float]:
    """Capture screen (or fixture), resize preserving aspect ratio, and return (img, data_url, cap_ms, enc_ms)."""
    t0 = time.perf_counter()
    if use_fixture:
        aspect_h = int(round(target_width * 9 / 16))
        img, _ = generate_ui_fixture(target_width, aspect_h, dark_mode_on=(step > 1), frame_idx=step)
        cap_ms = (time.perf_counter() - t0) * 1000.0
    else:
        assert sct is not None
        mon = sct.monitors[1]
        shot = sct.grab(mon)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        cap_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    if img.width != target_width:
        new_h = max(1, int(round(img.height * (target_width / img.width))))
        resized = img.resize((target_width, new_h), Image.Resampling.BILINEAR)
    else:
        resized = img

    buf = io.BytesIO()
    resized.save(buf, format="JPEG", quality=quality)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    enc_ms = (time.perf_counter() - t1) * 1000.0
    return resized, f"data:image/jpeg;base64,{b64}", cap_ms, enc_ms


def query_model_stream(
    client: httpx.Client,
    url: str,
    model: str,
    messages: List[Dict[str, Any]],
    enable_thinking: bool,
) -> Tuple[str, float, float, int, float]:
    """Stream next action from Qwen4-35B-A3B and return (raw_text, ttft_ms, total_ms, out_tokens, decode_tps)."""
    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": 512 if enable_thinking else 60,
        "temperature": 0.0,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": enable_thinking},
    }
    t_start = time.perf_counter()
    t_first: Optional[float] = None
    content_parts: List[str] = []
    out_tokens = 0
    chunks = 0

    with client.stream("POST", f"{url.rstrip('/')}/chat/completions", json=payload, timeout=120.0) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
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
                content_parts.append(c)

    t_end = time.perf_counter()
    total_ms = (t_end - t_start) * 1000.0
    ttft_ms = ((t_first - t_start) * 1000.0) if t_first else total_ms
    decode_ms = max(0.1, total_ms - ttft_ms)
    eff_tokens = out_tokens if out_tokens > 0 else chunks
    tps = ((eff_tokens - 1) / (decode_ms / 1000.0)) if eff_tokens > 1 else (eff_tokens / (total_ms / 1000.0))
    return "".join(content_parts).strip(), ttft_ms, total_ms, eff_tokens, tps


def parse_action(raw: str) -> Dict[str, Any]:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```$", "", cleaned).strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict) and "action" in obj:
            return obj
    except Exception:
        pass
    m = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict) and "action" in obj:
                return obj
        except Exception:
            pass
    return {"action": "wait", "ms": 250, "raw": raw}


def execute_live_action(act: Dict[str, Any], screen_w: float, screen_h: float) -> Optional[Tuple[float, float]]:
    """Execute parsed action via cross-platform backend and return new expected cursor position if moved."""
    return execute_action(act, screen_w, screen_h)


def save_dry_run_annotation(img: Image.Image, act: Dict[str, Any], step: int, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    annotated = img.copy()
    draw = ImageDraw.Draw(annotated)
    if "x" in act and "y" in act:
        px = int(round(float(act["x"]) * img.width / 1000.0))
        py = int(round(float(act["y"]) * img.height / 1000.0))
        r = max(10, int(img.width * 0.015))
        draw.ellipse((px - r, py - r, px + r, py + r), outline=(255, 45, 45), width=3)
        draw.line((px - r - 6, py, px + r + 6, py), fill=(255, 45, 45), width=2)
        draw.line((px, py - r - 6, px, py + r + 6), fill=(255, 45, 45), width=2)
    out_path = out_dir / f"step_{step:02d}.png"
    annotated.save(out_path)
    return out_path


def prune_frame_window(turns: List[Dict[str, Any]], max_frames: int) -> List[Dict[str, Any]]:
    """Keep only the most recent `max_frames` images across conversation turns (hard cap 4)."""
    cap = max(1, min(4, max_frames))
    # turns holds pairs of (user_msg_with_img, assistant_msg); strip image_url from older user turns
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


def main() -> None:
    parser = argparse.ArgumentParser(description="Freefall CLI computer-use prototype")
    parser.add_argument("--task", required=True, help="Instruction for the desktop agent")
    parser.add_argument("--url", default=os.environ.get("FREEFALL_URL", "http://localhost:8000/v1"))
    parser.add_argument("--model", default=os.environ.get("FREEFALL_MODEL", "qwen4-35b-a3b"))
    parser.add_argument("--width", type=int, default=960, help="Resize width for frames (default 960 sweet spot)")
    parser.add_argument("--quality", type=int, default=75, help="JPEG quality (default 75)")
    parser.add_argument("--max-frames", type=int, default=2, help="Sliding window of recent frames (max 4)")
    parser.add_argument("--max-steps", type=int, default=15, help="Maximum action steps")
    parser.add_argument("--settle-ms", type=int, default=180, help="Delay after live action for UI transitions (ms)")
    parser.add_argument("--think", action="store_true", help="Enable Qwen4 thinking mode (slower)")
    parser.add_argument("--live", action="store_true", help="Execute real mouse/keyboard events (otherwise dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Force dry-run (default if --live not set)")
    parser.add_argument("--fixture", action="store_true", help="Use synthetic UI fixture instead of live screen")
    parser.add_argument("--out-dir", default="dry_run_steps")
    args = parser.parse_args()

    live_mode = args.live and not args.dry_run
    screen_w, screen_h = get_logical_screen_size()
    print(f"Mini-Skydive | model={args.model} | mode={'LIVE' if live_mode else 'DRY-RUN'} | width={args.width} | screen={int(screen_w)}x{int(screen_h)}")
    if live_mode and not check_accessibility_trusted():
        print("[WARN] Accessibility permission (AXIsProcessTrusted) is False for this host process! Synthetic mouse/keyboard events may be ignored by macOS.")
    print(f"Task: {args.task}\n")

    turns: List[Dict[str, Any]] = []
    last_agent_cursor: Optional[Tuple[float, float]] = None
    out_dir = Path(args.out_dir)

    sct_ctx = None if args.fixture else mss.MSS()
    try:
        with httpx.Client(http2=False) as client:
            for step in range(1, args.max_steps + 1):
                if live_mode and last_agent_cursor is not None:
                    cur_x, cur_y = get_mouse_pos()
                    moved = math.hypot(cur_x - last_agent_cursor[0], cur_y - last_agent_cursor[1])
                    if moved > 25.0:
                        print(f"\n[ABORT] User mouse override detected (moved {moved:.1f} px). Stopping safely.")
                        break

                img, data_url, cap_ms, enc_ms = capture_screen(sct_ctx, args.width, args.quality, args.fixture, step)
                turns.append(
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": data_url}},
                            {"type": "text", "text": f"Step {step}. Task: {args.task}"},
                        ],
                    }
                )
                windowed = prune_frame_window(turns, args.max_frames)
                messages = [{"role": "system", "content": AGENT_SYSTEM_PROMPT}, *windowed]

                raw, ttft_ms, server_ms, out_toks, tps = query_model_stream(
                    client, args.url, args.model, messages, enable_thinking=args.think
                )
                act = parse_action(raw)
                turns.append({"role": "assistant", "content": raw or json.dumps(act)})

                e2e_ms = cap_ms + enc_ms + server_ms
                cpm = 60000.0 / e2e_ms if e2e_ms > 0 else 0.0
                print(
                    f"Step {step:02d} | act={act} | "
                    f"cap={cap_ms:.1f}ms enc={enc_ms:.1f}ms ttft={ttft_ms:.1f}ms srv={server_ms:.1f}ms "
                    f"total={e2e_ms:.1f}ms ({cpm:.1f} clicks/min, {out_toks} tok @ {tps:.1f} tok/s)"
                )

                if act.get("action") == "done":
                    print(f"Done: {act.get('reason', 'task finished')}")
                    break

                if live_mode:
                    new_pos = execute_live_action(act, screen_w, screen_h)
                    if new_pos is not None:
                        last_agent_cursor = new_pos
                    if args.settle_ms > 0:
                        time.sleep(args.settle_ms / 1000.0)
                else:
                    saved = save_dry_run_annotation(img, act, step, out_dir)
                    print(f"         dry-run saved -> {saved}")
    except KeyboardInterrupt:
        print("\nInterrupted by user (Ctrl+C). Exiting cleanly.")
    finally:
        if sct_ctx is not None:
            sct_ctx.close()


if __name__ == "__main__":
    main()
