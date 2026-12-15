"""Cross-platform local Speech-to-Text (Parakeet-MLX on Apple Silicon, faster-whisper on Windows/Linux)."""

from __future__ import annotations

import io
import os
import platform
import re
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import Tuple

import numpy as np

from backend.config import load_config

PARAKEET_CACHE_DIR = Path.home() / ".cache/huggingface/hub/models--mlx-community--parakeet-tdt-0.6b-v2/snapshots"

# Known Whisper hallucination phrases emitted on silence / mic pops
_WHISPER_HALLUCINATIONS = frozenset({
    "you",
    "thank you",
    "thanks",
    "thanks for watching",
    "thank you for watching",
    "thank you so much for watching",
    "please subscribe",
    "subscribe",
    "bye",
    "bye bye",
    "goodbye",
    "see you next time",
    "subtitles by the amara org community",
    "amara org",
    "mbc",
    "music",
    "applause",
    "silence",
    "blank audio",
})


def _filter_whisper_hallucination(text: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        return ""
    # Strip bracketed/parenthesized non-speech tags like [BLANK_AUDIO], (music)
    cleaned = re.sub(r"[\[(][^\]\)]{1,32}[\])]", " ", cleaned).strip()
    norm = re.sub(r"[^a-z0-9\s]+", "", cleaned.lower()).strip()
    norm = re.sub(r"\s+", " ", norm)
    if not norm or norm in _WHISPER_HALLUCINATIONS:
        return ""
    return cleaned


def _find_cached_parakeet_dir() -> str:
    if PARAKEET_CACHE_DIR.exists():
        snaps = sorted([p for p in PARAKEET_CACHE_DIR.iterdir() if p.is_dir()])
        if snaps:
            return str(snaps[-1])
    return "mlx-community/parakeet-tdt-0.6b-v2"


def _detect_whisper_device() -> Tuple[str, str]:
    try:
        import ctranslate2  # type: ignore

        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda", "float16"
    except Exception:
        pass
    return "cpu", "int8"


class LocalSTT:
    """Thread-safe local STT wrapper over Parakeet-MLX (macOS arm64) or faster-whisper (Win/Linux/CPU)."""

    def __init__(self) -> None:
        self.engine_name: str = "uninitialized"
        self._parakeet_model = None
        self._parakeet_get_logmel = None
        self._mx = None
        self._whisper_model = None
        self._load()

    def _load(self) -> None:
        if sys.platform == "darwin" and "/opt/homebrew/bin" not in os.environ.get("PATH", ""):
            os.environ["PATH"] = f"/opt/homebrew/bin:{os.environ.get('PATH', '')}"

        parakeet_exc: Exception | None = None
        if sys.platform == "darwin" and platform.machine() == "arm64":
            try:
                import mlx.core as mx
                import parakeet_mlx
                from parakeet_mlx.audio import get_logmel

                model_path = _find_cached_parakeet_dir()
                self._parakeet_model = parakeet_mlx.from_pretrained(model_path)
                self._parakeet_get_logmel = get_logmel
                self._mx = mx
                self.engine_name = (
                    f"parakeet-mlx ({Path(model_path).name if Path(model_path).exists() else model_path})"
                )
                for bucket_len in (32000, 64000, 128000):
                    silence = mx.zeros((bucket_len,), dtype=mx.float32)
                    mel = get_logmel(silence, self._parakeet_model.preprocessor_config)
                    _ = self._parakeet_model.generate(mel)
                return
            except Exception as exc:
                parakeet_exc = exc

        try:
            from faster_whisper import WhisperModel  # type: ignore

            stt_model = load_config().get("stt_model", "base.en")
            device, compute_type = _detect_whisper_device()
            probe_audio = np.zeros(4000, dtype=np.float32)
            try:
                model = WhisperModel(stt_model, device=device, compute_type=compute_type)
                # Verify inference actually works (e.g., cuBLAS/cuDNN DLLs present when device=="cuda").
                list(model.transcribe(probe_audio, beam_size=1)[0])
                self._whisper_model = model
                self.engine_name = f"faster-whisper ({stt_model}, {device})"
                return
            except Exception:
                if device == "cpu":
                    raise
                model = WhisperModel(stt_model, device="cpu", compute_type="int8")
                list(model.transcribe(probe_audio, beam_size=1)[0])
                self._whisper_model = model
                self.engine_name = f"faster-whisper ({stt_model}, cpu)"
                return
        except Exception as fw_err:
            raise RuntimeError(
                f"Failed to load local STT. parakeet={parakeet_exc}; faster-whisper={fw_err}"
            ) from fw_err

    def transcribe_wav_bytes(self, wav_bytes: bytes) -> Tuple[str, float]:
        """Transcribe 16 kHz mono WAV bytes and return (text, stt_ms)."""
        t0 = time.perf_counter()

        if self._parakeet_model is not None and self._mx is not None and self._parakeet_get_logmel is not None:
            text = self._transcribe_parakeet(wav_bytes)
        elif self._whisper_model is not None:
            text = self._transcribe_whisper(wav_bytes)
        else:
            raise RuntimeError("No STT backend loaded")

        stt_ms = (time.perf_counter() - t0) * 1000.0
        return text.strip(), stt_ms

    def _transcribe_parakeet(self, wav_bytes: bytes) -> str:
        mx = self._mx
        model = self._parakeet_model
        get_logmel = self._parakeet_get_logmel
        target_sr = int(model.preprocessor_config.sample_rate)

        try:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                sr = wf.getframerate()
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                pcm = wf.readframes(wf.getnframes())
            if sr == target_sr and ch == 1 and sw == 2:
                samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
                if len(samples) < int(model.preprocessor_config.hop_length):
                    return ""
                buckets = (32000, 64000, 128000, 192000)
                target_len = next((b for b in buckets if len(samples) <= b), None)
                if target_len is None:
                    target_len = ((len(samples) + 31999) // 32000) * 32000
                if len(samples) < target_len:
                    samples = np.pad(samples, (0, target_len - len(samples)), mode="constant")
                audio_arr = mx.array(samples)
                mel = get_logmel(audio_arr, model.preprocessor_config)
                res = model.generate(mel)[0]
                return res.text or ""
        except Exception:
            pass

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp:
            tmp.write(wav_bytes)
            tmp.flush()
            res = model.transcribe(tmp.name)
            return res.text or ""

    def _transcribe_whisper(self, wav_bytes: bytes) -> str:
        try:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                sr = wf.getframerate()
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                pcm = wf.readframes(wf.getnframes())
            if sr == 16000 and ch == 1 and sw == 2:
                samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
                if len(samples) < 1600:
                    return ""
                # Fast energy gate: skip near-silent buffers before running Whisper
                rms = float(np.sqrt(np.mean(samples * samples)))
                if rms < 0.0025:
                    return ""
                segments, _ = self._whisper_model.transcribe(
                    samples,
                    beam_size=1,
                    language="en",
                    condition_on_previous_text=False,
                    no_speech_threshold=0.6,
                    log_prob_threshold=-1.0,
                )
                kept = []
                for seg in segments:
                    if getattr(seg, "no_speech_prob", 0.0) > 0.72 and getattr(seg, "avg_logprob", 0.0) < -0.55:
                        continue
                    kept.append(seg.text)
                return _filter_whisper_hallucination(" ".join(kept))
        except Exception:
            pass

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp.write(wav_bytes)
            tmp_path = tmp.name
        try:
            segments, _ = self._whisper_model.transcribe(
                tmp_path,
                beam_size=1,
                language="en",
                condition_on_previous_text=False,
                no_speech_threshold=0.6,
            )
            return _filter_whisper_hallucination(" ".join(seg.text for seg in segments))
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
