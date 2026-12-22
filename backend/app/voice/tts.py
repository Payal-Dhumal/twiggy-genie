"""TTS adapter: Gemini TTS primary, Piper local CPU fallback, browser TTS final fallback."""

from __future__ import annotations

import base64
import hashlib
import io
import logging
import os
import re
import threading
import wave
from collections import OrderedDict
from pathlib import Path
from typing import Any

import httpx

from backend.app.config import ROOT_DIR

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_voice: Any | None = None
_checked_path: str | None = None

# Bounded in-memory TTS cache (max 64 entries) to avoid duplicate Gemini TTS API calls
_tts_cache_lock = threading.Lock()
_tts_cache: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
_TTS_CACHE_MAX = 64

DEFAULT_VOICE_PATH = ROOT_DIR / "models" / "piper" / "en_US-lessac-medium.onnx"
DEFAULT_GEMINI_TTS_KEY_FILE = ROOT_DIR / "gemini_tts_key.txt"
GEMINI_TTS_MODEL = os.getenv("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts")
GEMINI_TTS_VOICE = os.getenv("GEMINI_TTS_VOICE", "Kore")


def get_gemini_tts_key() -> str | None:
    env_key = os.getenv("GEMINI_TTS_API_KEY", "").strip()
    if env_key:
        return env_key
    if DEFAULT_GEMINI_TTS_KEY_FILE.exists():
        val = DEFAULT_GEMINI_TTS_KEY_FILE.read_text(encoding="utf-8").strip()
        if val:
            return val
    return None


def gemini_tts_available() -> bool:
    return bool(get_gemini_tts_key())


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


def _pcm16_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def synthesize_gemini_wav(text: str, timeout: float = 45.0) -> bytes | None:
    """Synthesize speech using Gemini TTS (returns WAV bytes or None on failure)."""
    api_key = get_gemini_tts_key()
    if not api_key:
        logger.warning("Gemini TTS skipped: no API key found")
        return None
    spoken = clean_text_for_speech(text)
    if not spoken:
        return None

    # Keep spoken turns concise & fast
    if len(spoken) > 380:
        spoken = spoken[:380].rsplit(" ", 1)[0]

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_TTS_MODEL}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": spoken}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": GEMINI_TTS_VOICE},
                }
            },
        },
    }
    try:
        resp = httpx.post(url, params={"key": api_key}, json=payload, timeout=timeout)
        if resp.status_code != 200:
            logger.warning("Gemini TTS HTTP %s: %s", resp.status_code, resp.text[:300])
            return None
        data = resp.json()
        part = data["candidates"][0]["content"]["parts"][0]["inlineData"]
        pcm_b64 = part.get("data", "")
        if not pcm_b64:
            logger.warning("Gemini TTS returned empty audio data")
            return None
        pcm_bytes = base64.b64decode(pcm_b64)
        mime = str(part.get("mimeType", ""))
        sample_rate = 24000
        rate_match = re.search(r"rate=(\d+)", mime)
        if rate_match:
            sample_rate = int(rate_match.group(1))
        return _pcm16_to_wav_bytes(pcm_bytes, sample_rate=sample_rate)
    except Exception as exc:
        logger.warning("Gemini TTS failed: %s", exc)
        return None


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
            voice.synthesize(spoken, wf)
    return buf.getvalue()


def preferred_tts_engine() -> str:
    if gemini_tts_available():
        return "gemini"
    if piper_available():
        return "piper"
    return "browser"


def synthesize_with_fallback(text: str) -> tuple[bytes | None, str]:
    """Try cache -> Gemini TTS -> Piper TTS -> browser speechSynthesis fallback."""
    spoken = clean_text_for_speech(text)
    if not spoken:
        return None, "browser"

    cache_key = hashlib.sha256(f"{GEMINI_TTS_MODEL}:{GEMINI_TTS_VOICE}:{spoken}".encode("utf-8")).hexdigest()
    with _tts_cache_lock:
        cached = _tts_cache.get(cache_key)
        if cached is not None:
            _tts_cache.move_to_end(cache_key)
            logger.info("TTS cache HIT (bytes=%d, engine=%s)", len(cached[0]), cached[1])
            return cached

    result: tuple[bytes | None, str] = (None, "browser")
    if gemini_tts_available():
        wav = synthesize_gemini_wav(spoken)
        if wav:
            result = (wav, "gemini")

    if result[0] is None and piper_available():
        try:
            wav = synthesize_wav(spoken)
            if wav:
                result = (wav, "piper")
        except Exception:
            pass

    if result[0] is not None:
        with _tts_cache_lock:
            _tts_cache[cache_key] = result
            _tts_cache.move_to_end(cache_key)
            while len(_tts_cache) > _TTS_CACHE_MAX:
                _tts_cache.popitem(last=False)

    return result
