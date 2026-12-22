"""CPU-friendly Piper TTS adapter with graceful fallback when voice model is absent."""

from __future__ import annotations

import io
import os
import re
import threading
import wave
from pathlib import Path
from typing import Any

from backend.app.config import ROOT_DIR

_lock = threading.Lock()
_voice: Any | None = None
_checked_path: str | None = None

DEFAULT_VOICE_PATH = ROOT_DIR / "models" / "piper" / "en_US-lessac-medium.onnx"


def get_piper_voice_path() -> Path:
    env_path = os.getenv("PIPER_VOICE_PATH", "").strip()
    if env_path:
        return Path(env_path)
    return DEFAULT_VOICE_PATH


def clean_text_for_speech(text: str) -> str:
    """Strip markdown markers so TTS sounds natural."""
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    cleaned = re.sub(r"\*([^*]+)\*", r"\1", cleaned)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"#{1,3}\s+", "", cleaned)
    cleaned = cleaned.replace("₹", " rupees ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def piper_available() -> bool:
    path = get_piper_voice_path()
    if not path.exists():
        return False
    try:
        import piper  # noqa: F401

        return True
    except ImportError:
        return False


def get_piper_voice() -> Any | None:
    global _voice, _checked_path
    path = get_piper_voice_path()
    path_str = str(path)
    if _voice is not None and _checked_path == path_str:
        return _voice
    if not path.exists():
        return None
    with _lock:
        if _voice is None or _checked_path != path_str:
            from piper import PiperVoice

            _voice = PiperVoice.load(path_str)
            _checked_path = path_str
    return _voice


def synthesize_wav(text: str) -> bytes | None:
    """Return WAV audio bytes synthesized by Piper on CPU, or None if unavailable."""
    spoken = clean_text_for_speech(text)
    if not spoken:
        return None
    voice = get_piper_voice()
    if voice is None:
        return None
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        if hasattr(voice, "synthesize_wav"):
            voice.synthesize_wav(spoken, wf)
        else:
            # Compatibility with older piper-tts API
            voice.synthesize(spoken, wf)
    return buf.getvalue()
