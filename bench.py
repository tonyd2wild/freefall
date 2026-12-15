"""Skydive-style speed, latency, and grounding-accuracy benchmark for Qwen4-35B-A3B."""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import re
import statistics
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import mss
from PIL import Image

from ui_fixture import BBox, generate_ui_fixture, generate_ultrawide_win_fixture
from backend.platform_control import draw_vlm_aids

RESOLUTIONS: List[Tuple[int, int]] = [
    (640, 360),
    (960, 540),
    (1280, 720),
    (1920, 1080),
]

ULTRAWIDE_RESOLUTIONS: List[Tuple[int, int]] = [
    (1280, 360),
    (1920, 540),
    (2560, 720),
]

SYSTEM_PROMPT = (
    "You are a fast macOS desktop control agent. "
    "Look at the screenshot and output ONLY a single-line JSON object with normalized [0..1000] coordinates, "
    "with (0,0) top-left and (1000,1000) bottom-right. "
    'Format: {"action":"click","x":500,"y":500}. No prose, no markdown fences.'
)


@dataclass
class StreamMetrics:
    ttft_ms: float
    total_ms: float
    decode_ms: float
    prompt_tokens: int
    completion_tokens: int
    reasoning_tokens: int
    decode_tps: float
    content: str
    reasoning_content: str
    error: Optional[str] = None


def encode_image_b64(img: Image.Image, quality: int = 75) -> Tuple[str, float, float]:
    """JPEG-encode PIL image and return (data_url, encode_ms, payload_kb)."""
    t0 = time.perf_counter()
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    raw = buf.getvalue()
    b64 = base64.b64encode(raw).decode("ascii")
    encode_ms = (time.perf_counter() - t0) * 1000.0
    payload_kb = len(b64) / 1024.0
    return f"data:image/jpeg;base64,{b64}", encode_ms, payload_kb


def stream_chat(
    client: httpx.Client,
    url: str,
    model: str,
    messages: List[Dict[str, Any]],
    max_tokens: int = 40,
    temperature: float = 0.0,
    enable_thinking: bool = False,
) -> StreamMetrics:
    """Send a streaming chat completion request and measure TTFT, decode tok/s, and usage."""
    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": enable_thinking},
    }

    t_start = time.perf_counter()
    t_first_token: Optional[float] = None
    content_parts: List[str] = []
    reasoning_parts: List[str] = []
    prompt_tokens = 0
    completion_tokens = 0
    chunk_count = 0
    reasoning_chunks = 0

    try:
        with client.stream("POST", f"{url.rstrip('/')}/chat/completions", json=payload, timeout=120.0) as resp:
            if resp.status_code != 200:
                body = resp.read().decode("utf-8", errors="replace")
                return StreamMetrics(
                    ttft_ms=0.0,
                    total_ms=(time.perf_counter() - t_start) * 1000.0,
                    decode_ms=0.0,
                    prompt_tokens=0,
                    completion_tokens=0,
                    reasoning_tokens=0,
                    decode_tps=0.0,
                    content="",
                    reasoning_content="",
                    error=f"HTTP {resp.status_code}: {body[:400]}",
                )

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
                    prompt_tokens = int(usage.get("prompt_tokens") or prompt_tokens)
                    completion_tokens = int(usage.get("completion_tokens") or completion_tokens)

                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                c_piece = delta.get("content")
                r_piece = delta.get("reasoning_content") or delta.get("reasoning")

                if c_piece or r_piece:
                    if t_first_token is None:
                        t_first_token = time.perf_counter()
                    chunk_count += 1
                if c_piece:
                    content_parts.append(c_piece)
                if r_piece:
                    reasoning_parts.append(r_piece)
                    reasoning_chunks += 1
    except Exception as exc:
        return StreamMetrics(
            ttft_ms=0.0,
            total_ms=(time.perf_counter() - t_start) * 1000.0,
            decode_ms=0.0,
            prompt_tokens=0,
            completion_tokens=0,
            reasoning_tokens=0,
            decode_tps=0.0,
            content="",
            reasoning_content="",
            error=str(exc),
        )

    t_end = time.perf_counter()
    total_ms = (t_end - t_start) * 1000.0
    ttft_ms = ((t_first_token - t_start) * 1000.0) if t_first_token else total_ms
    decode_ms = max(0.1, total_ms - ttft_ms)
    eff_tokens = completion_tokens if completion_tokens > 0 else chunk_count
    # For single-token or multi-token decode, measure tokens after first token over decode_ms when >1 token
    if eff_tokens > 1 and decode_ms > 1.0:
        decode_tps = (eff_tokens - 1) / (decode_ms / 1000.0)
    elif eff_tokens > 0:
        decode_tps = eff_tokens / (total_ms / 1000.0)
    else:
        decode_tps = 0.0

    return StreamMetrics(
        ttft_ms=ttft_ms,
        total_ms=total_ms,
        decode_ms=decode_ms,
        prompt_tokens=prompt_tokens,
        completion_tokens=eff_tokens,
        reasoning_tokens=reasoning_chunks,
        decode_tps=decode_tps,
        content="".join(content_parts).strip(),
        reasoning_content="".join(reasoning_parts).strip(),
    )


def parse_action_coords(text: str) -> Optional[Tuple[int, int]]:
    """Extract (x, y) normalized coordinates from model output."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```$", "", cleaned).strip()
    try:
        obj = json.loads(cleaned)
        if "x" in obj and "y" in obj:
            return int(round(float(obj["x"]))), int(round(float(obj["y"])))
    except Exception:
        pass
    m_x = re.search(r'"x"\s*:\s*([0-9]+(?:\.[0-9]+)?)', text)
    m_y = re.search(r'"y"\s*:\s*([0-9]+(?:\.[0-9]+)?)', text)
    if m_x and m_y:
        return int(round(float(m_x.group(1)))), int(round(float(m_y.group(1))))
    return None


def eval_grounding(pred: Optional[Tuple[int, int]], bbox: BBox, pad: int = 8) -> Tuple[bool, float]:
    """Return (hit_inside_bbox, euclidean_distance_to_bbox_center_in_1000_space)."""
    cx = (bbox[0] + bbox[2]) / 2.0
    cy = (bbox[1] + bbox[3]) / 2.0
    if pred is None:
        return False, 999.0
    px, py = pred
    hit = (bbox[0] - pad <= px <= bbox[2] + pad) and (bbox[1] - pad <= py <= bbox[3] + pad)
    dist = math.hypot(px - cx, py - cy)
    return hit, dist


def bench_ultrawide_grounding(
    client: httpx.Client,
    url: str,
    model: str,
    qualities: List[int] = [75, 85],
    ruler_modes: List[bool] = [False, True],
    two_stage_zoom: bool = False,
    with_window_context: bool = True,
) -> List[Dict[str, Any]]:
    """Run 12-target 32:9 Windows 11 ultrawide grounding sweep across resolutions, quality, rulers, and zoom."""
    ctx_label = "WITH Window Context" if with_window_context else "NO Window Context"
    print(f"\n## Ultrawide 32:9 Windows Grounding Sweep ({ctx_label}, 12 Small & Medium Targets)\n")
    sys_prompt_plain = (
        "You are a precise Windows 11 desktop control agent on a 32:9 ultrawide monitor. "
        "Use the Open windows bounds when provided to distinguish apps (e.g., Chrome vs Edge). "
        "Look at the screenshot and output ONLY a single-line JSON object using normalized [0..1000] coordinates "
        "where (0,0) is top-left and (1000,1000) is bottom-right. "
        'Format: {"action":"click","x":500,"y":500}. No prose, no markdown.'
    )
    sys_prompt_ruler = (
        "You are a precise Windows 11 desktop control agent on a 32:9 ultrawide monitor. "
        "The screenshot has 0..1000 coordinate ruler ticks along the top (x) and left (y) edges. "
        "Use the Open windows bounds when provided to distinguish apps (e.g., Chrome vs Edge). "
        "Output ONLY a single-line JSON object using normalized [0..1000] coordinates "
        "where (0,0) is top-left and (1000,1000) is bottom-right. "
        'Format: {"action":"click","x":500,"y":500}. No prose, no markdown.'
    )
    fixture_win_ctx = (
        "\nOpen windows (front-to-back, normalized 0..1000 bounds):\n"
        '- Google Chrome ("YouTube - Home") x=328..668, y=18..912 [FOCUSED]\n'
        '- Microsoft Edge ("GitHub - freefall") x=686..986, y=20..912\n'
        '- OBS Studio ("OBS Studio 31.0 - Profile: Stream") x=15..310, y=20..910'
        if with_window_context
        else ""
    )

    rows: List[Dict[str, Any]] = []
    # Base high-res canvas (simulates capturing 7680x2160 / 3840x1080 then downscaling)
    base_img, targets = generate_ultrawide_win_fixture(3840, 1080)

    for w, h in ULTRAWIDE_RESOLUTIONS:
        resized = base_img.resize((w, h), Image.Resampling.LANCZOS)
        for draw_ruler in ruler_modes:
            for q in qualities:
                frame = draw_vlm_aids(resized, draw_ruler=draw_ruler) if draw_ruler else resized
                data_url, enc_ms, kb = encode_image_b64(frame, quality=q)
                sp = sys_prompt_ruler if draw_ruler else sys_prompt_plain

                strict_hits = 0
                pad_hits = 0
                dists: List[float] = []
                totals: List[float] = []
                misses: List[Dict[str, Any]] = []

                for task_prompt, bbox in targets.items():
                    msgs = [
                        {"role": "system", "content": sp},
                        {
                            "role": "user",
                            "content": [
                                {"type": "image_url", "image_url": {"url": data_url}},
                                {"type": "text", "text": f"Task: {task_prompt}{fixture_win_ctx}"},
                            ],
                        },
                    ]
                    m = stream_chat(client, url, model, msgs, max_tokens=40, temperature=0.0, enable_thinking=False)
                    if m.error:
                        misses.append({"task": task_prompt, "error": m.error})
                        continue
                    pred = parse_action_coords(m.content)
                    step_ms = m.total_ms

                    # Optional two-stage crop refinement around initial prediction
                    if two_stage_zoom and pred is not None:
                        px0, py0 = pred
                        # Crop 26% width x 42% height region from full-res base_img around initial guess
                        half_w = 130.0
                        half_h = 210.0
                        cx1 = max(0.0, min(1000.0 - 2 * half_w, px0 - half_w))
                        cy1 = max(0.0, min(1000.0 - 2 * half_h, py0 - half_h))
                        cx2 = cx1 + 2 * half_w
                        cy2 = cy1 + 2 * half_h
                        crop_box_px = (
                            int(round(cx1 * base_img.width / 1000.0)),
                            int(round(cy1 * base_img.height / 1000.0)),
                            int(round(cx2 * base_img.width / 1000.0)),
                            int(round(cy2 * base_img.height / 1000.0)),
                        )
                        crop = base_img.crop(crop_box_px)
                        crop = draw_vlm_aids(crop, draw_ruler=True)
                        crop_url, _, _ = encode_image_b64(crop, quality=q)
                        m2 = stream_chat(
                            client,
                            url,
                            model,
                            [
                                {"role": "system", "content": sys_prompt_ruler},
                                {
                                    "role": "user",
                                    "content": [
                                        {"type": "image_url", "image_url": {"url": crop_url}},
                                        {"type": "text", "text": f"Zoomed-in view. Task: {task_prompt}"},
                                    ],
                                },
                            ],
                            max_tokens=40,
                            temperature=0.0,
                            enable_thinking=False,
                        )
                        step_ms += m2.total_ms
                        pred2 = parse_action_coords(m2.content)
                        if pred2 is not None:
                            # Map zoomed [0..1000] back to full-screen [0..1000]
                            rx = cx1 + (pred2[0] / 1000.0) * (cx2 - cx1)
                            ry = cy1 + (pred2[1] / 1000.0) * (cy2 - cy1)
                            pred = (int(round(rx)), int(round(ry)))

                    totals.append(step_ms)
                    s_hit, dist = eval_grounding(pred, bbox, pad=0)
                    p_hit, _ = eval_grounding(pred, bbox, pad=6)
                    if s_hit:
                        strict_hits += 1
                    if p_hit:
                        pad_hits += 1
                    else:
                        misses.append({"task": task_prompt, "pred": pred, "bbox": bbox, "err": round(dist, 1)})
                    dists.append(dist)

                n = len(targets)
                avg_ms = statistics.mean(totals) if totals else 0.0
                avg_err = statistics.mean(dists) if dists else 999.0
                row = {
                    "resolution": f"{w}x{h}",
                    "ruler": draw_ruler,
                    "quality": q,
                    "zoom": two_stage_zoom,
                    "payload_kb": round(kb, 1),
                    "enc_ms": round(enc_ms, 1),
                    "avg_vlm_ms": round(avg_ms, 1),
                    "strict_hits": strict_hits,
                    "pad6_hits": pad_hits,
                    "trials": n,
                    "strict_pct": round(100.0 * strict_hits / n, 1),
                    "pad6_pct": round(100.0 * pad_hits / n, 1),
                    "avg_err": round(avg_err, 1),
                    "misses": misses,
                }
                rows.append(row)
                print(
                    f"| {w}x{h} | ruler={str(draw_ruler):5s} | q={q} | zoom={str(two_stage_zoom):5s} | "
                    f"{kb:5.1f}KB | vlm={avg_ms:5.0f}ms | strict={strict_hits:2d}/{n} ({row['strict_pct']:5.1f}%) | "
                    f"±6={pad_hits:2d}/{n} ({row['pad6_pct']:5.1f}%) | err={avg_err:4.1f} |"
                )
    return rows


def bench_text_baseline(client: httpx.Client, url: str, model: str) -> List[Dict[str, Any]]:
    print("\n## 1. Text Baseline (DFlash2 Speculative Decode: Thinking OFF vs ON)\n")
    prompt = "List 8 macOS keyboard shortcuts for productivity with one-line descriptions."
    results = []
    for think in (False, True):
        msgs = [{"role": "user", "content": prompt}]
        m = stream_chat(client, url, model, msgs, max_tokens=220, temperature=0.0, enable_thinking=think)
        results.append(
            {
                "enable_thinking": think,
                "ttft_ms": round(m.ttft_ms, 1),
                "total_ms": round(m.total_ms, 1),
                "completion_tokens": m.completion_tokens,
                "reasoning_chunks": m.reasoning_tokens,
                "decode_tps": round(m.decode_tps, 1),
                "has_reasoning_content": bool(m.reasoning_content),
                "error": m.error,
            }
        )

    print("| Mode | TTFT (ms) | Total (ms) | Out Tokens | Reasoning Emitted | Decode (tok/s) |")
    print("|---|---:|---:|---:|---|---:|")
    for r in results:
        label = "Thinking ON" if r["enable_thinking"] else "Thinking OFF"
        remit = f"Yes ({r['reasoning_chunks']} chunks)" if r["has_reasoning_content"] else "No"
        print(f"| {label} | {r['ttft_ms']:.1f} | {r['total_ms']:.1f} | {r['completion_tokens']} | {remit} | **{r['decode_tps']:.1f}** |")
    return results


def bench_local_capture() -> Tuple[float, str, List[Dict[str, Any]]]:
    print("\n## 2. Local Mac Capture & JPEG Encode Overhead\n")
    live_capture_ok = False
    capture_times: List[float] = []
    sample_img: Optional[Image.Image] = None

    try:
        with mss.MSS() as sct:
            mon = sct.monitors[1]
            for _ in range(3):
                t0 = time.perf_counter()
                shot = sct.grab(mon)
                img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                capture_times.append((time.perf_counter() - t0) * 1000.0)
                sample_img = img
            # Check if Screen Recording permission produced an empty/black wallpaper-only frame or succeeded
            extrema = sample_img.convert("L").getextrema()
            live_capture_ok = extrema[1] > 0
    except Exception as exc:
        capture_times = []
        sample_img = None
        capture_note = f"Fallback to fixture (mss error: {exc})"

    if live_capture_ok and capture_times:
        avg_cap_ms = statistics.mean(capture_times)
        capture_note = f"Live mss capture ({sample_img.width}x{sample_img.height})"
    else:
        avg_cap_ms = 22.0  # typical mss capture baseline if headless/permission-blocked
        sample_img, _ = generate_ui_fixture(1920, 1080)
        if not capture_times:
            capture_note = "Fallback to fixture (mss unavailable)"
        else:
            capture_note = f"Live mss ran ({statistics.mean(capture_times):.1f} ms) on {sample_img.width}x{sample_img.height}"

    print(f"Capture source: `{capture_note}` — avg capture time: **{avg_cap_ms:.1f} ms**\n")
    # Warm up Pillow resize + JPEG codec so the first resolution isn't skewed by lazy plugin load
    encode_image_b64(sample_img.resize((640, 360), Image.Resampling.BILINEAR), quality=75)
    rows = []
    print("| Target Res | Resize + JPEG (ms) | Total Capture+Encode (ms) | Payload (KB) |")
    print("|---|---:|---:|---:|")
    for w, h in RESOLUTIONS:
        t0 = time.perf_counter()
        resized = sample_img.resize((w, h), Image.Resampling.BILINEAR)
        _, _, kb = encode_image_b64(resized, quality=75)
        enc_ms = (time.perf_counter() - t0) * 1000.0
        total_cap_enc = avg_cap_ms + enc_ms
        rows.append(
            {
                "resolution": f"{w}x{h}",
                "capture_ms": round(avg_cap_ms, 1),
                "resize_encode_ms": round(enc_ms, 1),
                "total_local_ms": round(total_cap_enc, 1),
                "payload_kb": round(kb, 1),
            }
        )
        print(f"| {w}x{h} | {enc_ms:.1f} | {total_cap_enc:.1f} | {kb:.1f} |")

    return avg_cap_ms, capture_note, rows


def bench_vision_sweep(
    client: httpx.Client,
    url: str,
    model: str,
    local_capture_rows: List[Dict[str, Any]],
    runs_per_res: int = 3,
) -> Dict[str, Any]:
    print("\n## 3. Vision Computer-Use Action Loop Sweep (Qwen4-35B-A3B on 3090)\n")
    local_map = {r["resolution"]: r for r in local_capture_rows}
    sweep_rows: List[Dict[str, Any]] = []

    for w, h in RESOLUTIONS:
        res_key = f"{w}x{h}"
        img, targets = generate_ui_fixture(w, h)
        data_url, _, payload_kb = encode_image_b64(img, quality=75)
        target_items = list(targets.items())[:runs_per_res]

        ttfts, totals, dec_ms_list, dec_tps_list, ptoks, ctoks = [], [], [], [], [], []
        hits = 0
        dists: List[float] = []
        last_err: Optional[str] = None
        sample_outputs: List[str] = []

        for task_prompt, bbox in target_items:
            msgs = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": data_url}},
                        {"type": "text", "text": f"Task: {task_prompt}"},
                    ],
                },
            ]
            m = stream_chat(client, url, model, msgs, max_tokens=40, temperature=0.0, enable_thinking=False)
            if m.error:
                last_err = m.error
                break
            ttfts.append(m.ttft_ms)
            totals.append(m.total_ms)
            dec_ms_list.append(m.decode_ms)
            dec_tps_list.append(m.decode_tps)
            ptoks.append(m.prompt_tokens)
            ctoks.append(m.completion_tokens)
            sample_outputs.append(m.content)

            pred = parse_action_coords(m.content)
            hit, dist = eval_grounding(pred, bbox)
            if hit:
                hits += 1
            dists.append(dist)

        if last_err:
            print(f"ERROR at {res_key}: {last_err}")
            sweep_rows.append({"resolution": res_key, "error": last_err})
            continue

        avg_ttft = statistics.mean(ttfts)
        avg_total = statistics.mean(totals)
        avg_dec_ms = statistics.mean(dec_ms_list)
        avg_dec_tps = statistics.mean(dec_tps_list)
        avg_ptoks = int(round(statistics.mean(ptoks)))
        avg_ctoks = int(round(statistics.mean(ctoks)))
        local_ms = local_map[res_key]["total_local_ms"]
        e2e_ms = local_ms + avg_total
        clicks_per_min = 60000.0 / e2e_ms if e2e_ms > 0 else 0.0
        avg_dist = statistics.mean(dists) if dists else 999.0

        sweep_rows.append(
            {
                "resolution": res_key,
                "payload_kb": round(payload_kb, 1),
                "prompt_tokens": avg_ptoks,
                "completion_tokens": avg_ctoks,
                "ttft_ms": round(avg_ttft, 1),
                "decode_ms": round(avg_dec_ms, 1),
                "decode_tps": round(avg_dec_tps, 1),
                "server_total_ms": round(avg_total, 1),
                "local_cap_enc_ms": round(local_ms, 1),
                "e2e_ms": round(e2e_ms, 1),
                "clicks_per_min": round(clicks_per_min, 1),
                "hits": hits,
                "trials": len(target_items),
                "avg_err_norm1000": round(avg_dist, 1),
                "sample_outputs": sample_outputs,
            }
        )

    print("| Res | Payload | Prompt Toks | TTFT (ms) | Decode (ms) | Decode tok/s | E2E Cycle (ms) | Clicks/min | Accuracy (err/1000) |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for r in sweep_rows:
        if "error" in r:
            print(f"| {r['resolution']} | ERROR | - | - | - | - | - | - | {r['error']} |")
            continue
        print(
            f"| {r['resolution']} | {r['payload_kb']:.1f} KB | {r['prompt_tokens']} | "
            f"{r['ttft_ms']:.1f} | {r['decode_ms']:.1f} | {r['decode_tps']:.1f} | "
            f"**{r['e2e_ms']:.1f}** | **{r['clicks_per_min']:.1f}** | "
            f"{r['hits']}/{r['trials']} ({r['avg_err_norm1000']:.1f}) |"
        )

    # Also test 1280x720 with Thinking ON to measure reasoning penalty
    img_720, targets_720 = generate_ui_fixture(1280, 720)
    data_url_720, _, _ = encode_image_b64(img_720, quality=75)
    task_prompt, bbox = next(iter(targets_720.items()))
    think_msgs = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": data_url_720}},
                {"type": "text", "text": f"Task: {task_prompt}"},
            ],
        },
    ]
    m_think = stream_chat(client, url, model, think_msgs, max_tokens=512, temperature=0.0, enable_thinking=True)
    pred_t = parse_action_coords(m_think.content)
    hit_t, dist_t = eval_grounding(pred_t, bbox)
    think_e2e = local_map["1280x720"]["total_local_ms"] + m_think.total_ms
    think_info = {
        "resolution": "1280x720",
        "enable_thinking": True,
        "ttft_ms": round(m_think.ttft_ms, 1),
        "total_ms": round(m_think.total_ms, 1),
        "e2e_ms": round(think_e2e, 1),
        "completion_tokens": m_think.completion_tokens,
        "decode_tps": round(m_think.decode_tps, 1),
        "clicks_per_min": round(60000.0 / think_e2e, 1) if think_e2e > 0 else 0.0,
        "hit": hit_t,
        "err_norm1000": round(dist_t, 1),
        "error": m_think.error,
    }
    print(
        f"\n*Thinking ON penalty at 1280x720:* TTFT **{think_info['ttft_ms']:.1f} ms**, "
        f"Out **{think_info['completion_tokens']} tok** @ {think_info['decode_tps']:.1f} tok/s, "
        f"E2E **{think_info['e2e_ms']:.1f} ms** (**{think_info['clicks_per_min']:.1f} clicks/min**), "
        f"hit={think_info['hit']} (err={think_info['err_norm1000']})."
    )
    return {"sweep": sweep_rows, "thinking_on_720p": think_info}


def bench_multiframe_stream(client: httpx.Client, url: str, model: str) -> List[Dict[str, Any]]:
    print("\n## 4. Sliding-Window Multi-Frame Stream (960x540, 1 → 4 frames)\n")
    w, h = 960, 540
    messages: List[Dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    tasks = [
        "Click the Dark Mode toggle switch",
        "Click the Search settings input box in the sidebar",
        "Click the Terminal icon in the bottom dock",
        "Click the Reset Defaults blue button",
    ]
    rows: List[Dict[str, Any]] = []

    for idx, task_prompt in enumerate(tasks, start=1):
        img, _ = generate_ui_fixture(w, h, dark_mode_on=(idx > 1), frame_idx=idx)
        data_url, enc_ms, _ = encode_image_b64(img, quality=75)
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": data_url}},
                    {"type": "text", "text": f"Frame {idx}. Task: {task_prompt}"},
                ],
            }
        )
        m = stream_chat(client, url, model, messages, max_tokens=40, temperature=0.0, enable_thinking=False)
        if m.error:
            rows.append({"frames_in_context": idx, "error": m.error})
            break
        messages.append({"role": "assistant", "content": m.content or '{"action":"wait"}'})
        rows.append(
            {
                "frames_in_context": idx,
                "prompt_tokens": m.prompt_tokens,
                "ttft_ms": round(m.ttft_ms, 1),
                "total_ms": round(m.total_ms, 1),
                "decode_tps": round(m.decode_tps, 1),
                "output": m.content,
            }
        )

    print("| Frames in Context | Prompt Tokens | TTFT (ms) | Total Server (ms) | Decode (tok/s) |")
    print("|---:|---:|---:|---:|---:|")
    for r in rows:
        if "error" in r:
            print(f"| {r['frames_in_context']} | ERROR | - | - | {r['error']} |")
        else:
            print(f"| {r['frames_in_context']} | {r['prompt_tokens']} | {r['ttft_ms']:.1f} | {r['total_ms']:.1f} | {r['decode_tps']:.1f} |")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark vision models for Freefall real-time computer use")
    parser.add_argument("--url", default=os.environ.get("FREEFALL_URL", "http://localhost:8000/v1"))
    parser.add_argument("--model", default=os.environ.get("FREEFALL_MODEL", "qwen4-35b-a3b"))
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--ultrawide", action="store_true", help="Run 32:9 ultrawide Windows grounding sweep")
    parser.add_argument("--zoom", action="store_true", help="Include two-stage crop zoom in ultrawide sweep")
    parser.add_argument("--out", default="bench_results.json")
    args = parser.parse_args()

    print(f"Benchmarking `{args.model}` at `{args.url}` ...")
    with httpx.Client(http2=False) as client:
        # Warmup
        w = stream_chat(
            client,
            args.url,
            args.model,
            [{"role": "user", "content": "Reply with OK."}],
            max_tokens=8,
            temperature=0.0,
            enable_thinking=False,
        )
        if w.error:
            raise SystemExit(f"Warmup failed: {w.error}")
        print(f"Warmup OK ({w.total_ms:.1f} ms, content={w.content!r})")

        if args.ultrawide:
            uw_rows = bench_ultrawide_grounding(
                client,
                args.url,
                args.model,
                qualities=[75, 85],
                ruler_modes=[False, True],
                two_stage_zoom=False,
            )
            zoom_rows: List[Dict[str, Any]] = []
            if args.zoom:
                zoom_rows = bench_ultrawide_grounding(
                    client,
                    args.url,
                    args.model,
                    qualities=[85],
                    ruler_modes=[True],
                    two_stage_zoom=True,
                )
            summary = {
                "url": args.url,
                "model": args.model,
                "mode": "ultrawide_32_9",
                "single_stage": uw_rows,
                "two_stage_zoom": zoom_rows,
            }
            Path(args.out).write_text(json.dumps(summary, indent=2))
            print(f"\nSaved ultrawide results to `{args.out}`.")
            return

        text_res = bench_text_baseline(client, args.url, args.model)
        avg_cap_ms, cap_note, local_rows = bench_local_capture()
        vision_res = bench_vision_sweep(client, args.url, args.model, local_rows, runs_per_res=args.runs)
        stream_res = bench_multiframe_stream(client, args.url, args.model)

    summary = {
        "url": args.url,
        "model": args.model,
        "capture_note": cap_note,
        "avg_capture_ms": round(avg_cap_ms, 1),
        "text_baseline": text_res,
        "local_capture_encode": local_rows,
        "vision_sweep": vision_res,
        "multiframe_stream": stream_res,
    }
    Path(args.out).write_text(json.dumps(summary, indent=2))
    print(f"\nSaved full results to `{args.out}`.")


if __name__ == "__main__":
    main()
