"""FastAPI + WebSocket server for Freefall."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from collections import deque
from contextlib import asynccontextmanager
from typing import Any, Deque, Dict, Set

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from backend.agent import FreefallAgent
from backend.platform_control import check_accessibility_trusted, check_screen_recording_trusted, sanitize_text
from backend.stt import LocalSTT

_STOP_RE = re.compile(
    r"\b(stop|cancel|abort|freeze|never\s*mind|nevermind|hold\s+on|shut\s+up|relax|stop\s+there|stop\s+spamming)\b",
    re.IGNORECASE,
)


def is_voice_stop_command(text: str) -> bool:
    """Return True if a short spoken utterance is an explicit stop/abort command."""
    cleaned = sanitize_text(text).strip()
    if not cleaned:
        return False
    words = cleaned.split()
    return len(words) <= 12 and bool(_STOP_RE.search(cleaned))


class Hub:
    def __init__(self) -> None:
        self.clients: Set[WebSocket] = set()
        self.stt: LocalSTT | None = None
        self.agent: FreefallAgent | None = None
        self._stt_lock = asyncio.Lock()
        self.events: Deque[Dict[str, Any]] = deque(maxlen=40)

    async def broadcast(self, event: Dict[str, Any]) -> None:
        ev_type = event.get("type")
        if ev_type in ("transcript", "action", "error", "log", "state"):
            rec = {"ts": round(time.time(), 3), **event}
            self.events.append(rec)
            if ev_type in ("transcript", "action", "error", "log"):
                print(f"[freefall] {ev_type}: {json.dumps(event)}", flush=True)
        dead: list[WebSocket] = []
        payload = json.dumps(event)
        for ws in list(self.clients):
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


hub = Hub()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    hub.stt = await asyncio.to_thread(LocalSTT)
    hub.agent = FreefallAgent(hub.broadcast)
    try:
        yield
    finally:
        if hub.agent is not None:
            await hub.agent.close()


app = FastAPI(title="Freefall Backend", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health() -> Dict[str, Any]:
    return {
        "ok": True,
        "platform": sys.platform,
        "stt_engine": hub.stt.engine_name if hub.stt else "loading",
        "accessibility_trusted": check_accessibility_trusted(),
        "screen_recording_trusted": check_screen_recording_trusted(),
        "endpoint": hub.agent.config.url if hub.agent else "",
        "model": hub.agent.config.model if hub.agent else "",
        "mode": hub.agent.config.mode if hub.agent else "act",
        "presets": hub.agent.config.presets if hub.agent else [],
    }


@app.get("/debug")
async def debug_events() -> Dict[str, Any]:
    return {"events": list(hub.events)}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    hub.clients.add(ws)
    if hub.agent is not None:
        cfg_safe = {k: v for k, v in hub.agent.config.__dict__.items() if k not in ("api_key", "presets")}
        await ws.send_text(json.dumps({
            "type": "hello",
            "platform": sys.platform,
            "config": cfg_safe,
            "presets": hub.agent.config.presets,
            "stt_engine": hub.stt.engine_name if hub.stt else "loading",
            "accessibility_trusted": check_accessibility_trusted(),
            "screen_recording_trusted": check_screen_recording_trusted(),
        }))
    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                wav_bytes = msg["bytes"]
                if not wav_bytes or hub.stt is None or hub.agent is None:
                    continue
                async with hub._stt_lock:
                    text, stt_ms = await asyncio.to_thread(hub.stt.transcribe_wav_bytes, wav_bytes)
                text = sanitize_text(text).strip()
                # Ignore empty or punctuation-only transcripts
                if not re.sub(r"[\s.,!?;:\-]+", "", text):
                    text = ""
                await hub.broadcast({
                    "type": "transcript",
                    "text": text,
                    "stt_ms": round(stt_ms, 1),
                })
                if text:
                    if is_voice_stop_command(text):
                        await hub.agent.stop(reason="voice_stop")
                        await hub.broadcast({"type": "log", "level": "warn", "message": "Voice stop triggered."})
                    else:
                        await hub.agent.start_or_redirect(text)
            elif msg.get("text") is not None:
                try:
                    data = json.loads(msg["text"])
                except json.JSONDecodeError:
                    continue
                kind = data.get("type")
                if kind == "ping":
                    await ws.send_text(json.dumps({"type": "pong"}))
                elif kind == "stop" or kind == "interrupt":
                    if hub.agent is not None:
                        await hub.agent.stop(reason=kind)
                elif kind == "config":
                    if hub.agent is not None:
                        cfg = hub.agent.update_config(data.get("config") or data)
                        cfg_safe = {k: v for k, v in cfg.items() if k not in ("api_key", "presets")}
                        await hub.broadcast({"type": "config", "config": cfg_safe})
                elif kind == "task":
                    goal = sanitize_text(str(data.get("text") or "")).strip()
                    use_fixture = bool(data.get("use_fixture", False))
                    print(f"[freefall] task: {goal!r} (fixture={use_fixture})", flush=True)
                    if goal and hub.agent is not None:
                        await hub.agent.start_or_redirect(goal, use_fixture=use_fixture)
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(ws)


def main() -> None:
    host = os.environ.get("FREEFALL_HOST") or os.environ.get("SKYDIVE_HOST", "127.0.0.1")
    port = int(os.environ.get("FREEFALL_PORT") or os.environ.get("SKYDIVE_PORT", "8765"))
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
