"""Configuration loader for Freefall (reads local freefall.config.json or public example)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List

ROOT_DIR = Path(__file__).resolve().parent.parent
LOCAL_CONFIG_PATH = ROOT_DIR / "freefall.config.json"
USER_CONFIG_PATH = Path.home() / ".freefall" / "freefall.config.json"
EXAMPLE_CONFIG_PATH = ROOT_DIR / "freefall.config.example.json"

DEFAULT_PRESETS: List[Dict[str, str]] = [
    {
        "id": "local-vllm",
        "label": "Local vLLM (8000)",
        "url": "http://localhost:8000/v1",
        "model": "qwen4-35b-a3b",
        "api_key": "",
    }
]


def load_config() -> Dict[str, Any]:
    """Load presets and runtime defaults from local config, example config, and env vars."""
    data: Dict[str, Any] = {}
    for candidate in (LOCAL_CONFIG_PATH, USER_CONFIG_PATH, EXAMPLE_CONFIG_PATH):
        if candidate.exists():
            try:
                parsed = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    data = parsed
                    break
            except Exception:
                continue

    raw_presets = data.get("presets")
    presets: List[Dict[str, str]] = []
    if isinstance(raw_presets, list):
        for idx, item in enumerate(raw_presets):
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            model = str(item.get("model") or "").strip()
            if not url or not model:
                continue
            presets.append({
                "id": str(item.get("id") or f"preset-{idx}"),
                "label": str(item.get("label") or model),
                "url": url,
                "model": model,
                "api_key": str(item.get("api_key") or ""),
            })
    if not presets:
        presets = list(DEFAULT_PRESETS)

    env_url = os.environ.get("FREEFALL_URL", "").strip()
    env_model = os.environ.get("FREEFALL_MODEL", "").strip()
    env_key = os.environ.get("FREEFALL_API_KEY", "").strip()
    if env_url or env_model:
        custom = {
            "id": "env-override",
            "label": f"Env ({env_model or presets[0]['model']})",
            "url": env_url or presets[0]["url"],
            "model": env_model or presets[0]["model"],
            "api_key": env_key or presets[0].get("api_key", ""),
        }
        presets = [custom, *presets]

    first = presets[0]
    return {
        "url": first["url"],
        "model": first["model"],
        "api_key": env_key or first.get("api_key", ""),
        "stt_model": os.environ.get("FREEFALL_STT_MODEL", "").strip() or str(data.get("stt_model") or "base.en"),
        "presets": presets,
    }
