"""TTS adapter: Gemini TTS primary, Piper local CPU fallback, browser TTS final fallback.

Includes:
- x-goog-api-key header (never leaks key in URL/httpx logs)
- mtime-cached key loading
- sentence-boundary chunking with PCM concatenation (no silent 380-char cutoff)
- separate cache namespaces (gemini vs piper) + bounded LRU (64 entries)
- in-flight request deduplication (no thundering herd)
- 60s circuit breaker after 429/timeout
- native async httpx.AsyncClient so WebSocket cancellation aborts immediately
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import logging
import os
import re
import threading
import time
import wave
from collections import OrderedDict
from pathlib import Path
from typing import Any

import httpx

from backend.app.config import ROOT_DIR

logger = logging.getLogger(__name__)

_piper_lock = threading.Lock()
_voice: Any | None = None
_checked_path: str | None = None

# Key file cache (reloaded only when mtime changes)
_key_lock = threading.Lock()
_cached_key: str | None = None
_cached_key_mtime: float = -1.0

# Bounded in-memory TTS cache (max 64 entries)
_tts_cache_lock = threading.Lock()
_tts_cache: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
_TTS_CACHE_MAX = 64

# In-flight deduplication for concurrent identical requests (per event loop key)
_inflight: dict[str, asyncio.Future[tuple[bytes | None, str, bool]]] = {}

# Circuit breaker for Gemini TTS on transient 429/timeout failures
_gemini_cooldown_until: float = 0.0
_GEMINI_COOLDOWN_SEC = 60.0

DEFAULT_VOICE_PATH = ROOT_DIR / "models" / "piper" / "en_US-lessac-medium.onnx"
DEFAULT_GEMINI_TTS_KEY_FILE = ROOT_DIR / "gemini_tts_key.txt"
GEMINI_TTS_MODEL = os.getenv("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts")
GEMINI_TTS_VOICE = os.getenv("GEMINI_TTS_VOICE", "Kore")
CHUNK_CHAR_LIMIT = 360

_EMOJI_RE = re.compile(
    "["
    "\U0001f300-\U0001faff"
    "\U00002600-\U000027bf"
    "\U0000fe0f"
    "]+",
    flags=re.UNICODE,
)


def get_gemini_tts_key() -> str | None:
    env_key = os.getenv("GEMINI_TTS_API_KEY", "").strip()
    if env_key:
        return env_key
    global _cached_key, _cached_key_mtime
    if not DEFAULT_GEMINI_TTS_KEY_FILE.exists():
        return None
    try:
        mtime = DEFAULT_GEMINI_TTS_KEY_FILE.stat().st_mtime
    except OSError:
        return _cached_key
    with _key_lock:
        if mtime != _cached_key_mtime:
            val = DEFAULT_GEMINI_TTS_KEY_FILE.read_text(encoding="utf-8").strip()
            _cached_key = val or None
            _cached_key_mtime = mtime
        return _cached_key


def gemini_tts_available() -> bool:
    if not get_gemini_tts_key():
        return False
    return time.monotonic() >= _gemini_cooldown_until


def _trip_gemini_breaker(reason: str) -> None:
    global _gemini_cooldown_until
    _gemini_cooldown_until = time.monotonic() + _GEMINI_COOLDOWN_SEC
    logger.warning("Gemini TTS circuit breaker tripped for %.0fs (%s)", _GEMINI_COOLDOWN_SEC, reason)


def get_piper_voice_path() -> Path:
    env_path = os.getenv("PIPER_VOICE_PATH", "").strip()
    if env_path:
        return Path(env_path)
    return DEFAULT_VOICE_PATH


def clean_text_for_speech(text: str) -> str:
    """Normalize text for natural TTS narration (markdown, IDs, emojis, symbols)."""
    if not text:
        return ""
    # Markdown links [label](url) -> label
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    # Remove bold/italic/code/heading markers
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"__([^_]+)__", r"\1", cleaned)
    cleaned = re.sub(r"\*([^*\n]+)\*", r"\1", cleaned)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"^\s*#{1,6}\s+", "", cleaned, flags=re.M)
    # Strip numbered/bullet list prefixes
    cleaned = re.sub(r"^\s*(?:\d+\.|[-*•])\s+", "", cleaned, flags=re.M)
    # Remove parenthetical raw catalog IDs like (dish D0011) or (R045)
    cleaned = re.sub(r"\(\s*(?:dish|restaurant|id)?\s*[RD]\d{3,4}\s*\)", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\b[RD]\d{3,4}\b", "", cleaned)
    # Currency & underscores
    cleaned = re.sub(r"₹\s*(\d)", r"rupees \1", cleaned)
    cleaned = cleaned.replace("₹", " rupees ")
    cleaned = cleaned.replace("_", " ")
    # Strip emojis & decorative symbols
    cleaned = _EMOJI_RE.sub(" ", cleaned)
    cleaned = re.sub(r"[*_`#]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _split_into_chunks(text: str, max_chars: int = CHUNK_CHAR_LIMIT) -> list[str]:
    """Split text on sentence boundaries so long replies are never cut off mid-sentence."""
    if len(text) <= max_chars:
        return [text]
    sentences = re.split(r"(?<=[.!?])\s+", text)
    chunks: list[str] = []
    current = ""
    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        if len(sent) > max_chars:
            # Split long single sentence on commas/spaces
            words = sent.split()
            for w in words:
                candidate = f"{current} {w}".strip()
                if len(candidate) <= max_chars:
                    current = candidate
                else:
                    if current:
                        chunks.append(current)
                    current = w
        elif len(f"{current} {sent}".strip()) <= max_chars:
            current = f"{current} {sent}".strip()
        else:
            if current:
                chunks.append(current)
            current = sent
    if current:
        chunks.append(current)
    return chunks


def _pcm16_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _extract_gemini_pcm(data: dict[str, Any]) -> tuple[bytes, int] | None:
    candidates = data.get("candidates") or []
    if not candidates:
        logger.warning("Gemini TTS returned no candidates (promptFeedback=%s)", data.get("promptFeedback"))
        return None
    cand = candidates[0]
    parts = (cand.get("content") or {}).get("parts") or []
    for part in parts:
        inline = part.get("inlineData")
        if inline and inline.get("data"):
            pcm_bytes = base64.b64decode(inline["data"])
            mime = str(inline.get("mimeType", ""))
            sample_rate = 24000
            m = re.search(r"rate\s*=\s*(\d+)", mime, re.I)
            if m:
                sample_rate = int(m.group(1))
            return pcm_bytes, sample_rate
    logger.warning("Gemini TTS returned no inlineData audio (finishReason=%s)", cand.get("finishReason"))
    return None


async def synthesize_gemini_wav_async(text: str, timeout: float = 45.0) -> bytes | None:
    """Async Gemini TTS synthesis with chunking and x-goog-api-key header."""
    api_key = get_gemini_tts_key()
    if not api_key:
        return None
    if time.monotonic() < _gemini_cooldown_until:
        return None

    spoken = clean_text_for_speech(text)
    if not spoken:
        return None

    chunks = _split_into_chunks(spoken, CHUNK_CHAR_LIMIT)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_TTS_MODEL}:generateContent"
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    all_pcm = bytearray()
    sample_rate = 24000

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            for chunk in chunks:
                payload = {
                    "contents": [{"parts": [{"text": chunk}]}],
                    "generationConfig": {
                        "responseModalities": ["AUDIO"],
                        "speechConfig": {
                            "voiceConfig": {
                                "prebuiltVoiceConfig": {"voiceName": GEMINI_TTS_VOICE},
                            }
                        },
                    },
                }
                resp = await client.post(url, headers=headers, json=payload)
                if resp.status_code == 429:
                    _trip_gemini_breaker("HTTP 429 rate limit")
                    return None
                if resp.status_code != 200:
                    logger.warning("Gemini TTS HTTP %s: %s", resp.status_code, resp.text[:300])
                    return None
                extracted = _extract_gemini_pcm(resp.json())
                if extracted is None:
                    return None
                pcm_bytes, sample_rate = extracted
                all_pcm.extend(pcm_bytes)
        if not all_pcm:
            return None
        return _pcm16_to_wav_bytes(bytes(all_pcm), sample_rate=sample_rate)
    except httpx.TimeoutException:
        _trip_gemini_breaker("timeout")
        return None
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Gemini TTS failed: %s", exc)
        return None


def synthesize_gemini_wav(text: str, timeout: float = 45.0) -> bytes | None:
    """Synchronous wrapper kept for tests/scripts."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(synthesize_gemini_wav_async(text, timeout=timeout))
    # Fallback when called inside a running loop without await
    api_key = get_gemini_tts_key()
    if not api_key or time.monotonic() < _gemini_cooldown_until:
        return None
    spoken = clean_text_for_speech(text)
    if not spoken:
        return None
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_TTS_MODEL}:generateContent"
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    all_pcm = bytearray()
    sample_rate = 24000
    try:
        with httpx.Client(timeout=timeout) as client:
            for chunk in _split_into_chunks(spoken, CHUNK_CHAR_LIMIT):
                payload = {
                    "contents": [{"parts": [{"text": chunk}]}],
                    "generationConfig": {
                        "responseModalities": ["AUDIO"],
                        "speechConfig": {
                            "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": GEMINI_TTS_VOICE}}
                        },
                    },
                }
                resp = client.post(url, headers=headers, json=payload)
                if resp.status_code == 429:
                    _trip_gemini_breaker("HTTP 429 rate limit")
                    return None
                if resp.status_code != 200:
                    logger.warning("Gemini TTS HTTP %s: %s", resp.status_code, resp.text[:300])
                    return None
                extracted = _extract_gemini_pcm(resp.json())
                if extracted is None:
                    return None
                pcm_bytes, sample_rate = extracted
                all_pcm.extend(pcm_bytes)
        return _pcm16_to_wav_bytes(bytes(all_pcm), sample_rate=sample_rate) if all_pcm else None
    except httpx.TimeoutException:
        _trip_gemini_breaker("timeout")
        return None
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
    with _piper_lock:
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


def _cache_get(key: str) -> tuple[bytes, str] | None:
    with _tts_cache_lock:
        cached = _tts_cache.get(key)
        if cached is not None:
            _tts_cache.move_to_end(key)
        return cached


def _cache_put(key: str, value: tuple[bytes, str]) -> None:
    with _tts_cache_lock:
        _tts_cache[key] = value
        _tts_cache.move_to_end(key)
        while len(_tts_cache) > _TTS_CACHE_MAX:
            _tts_cache.popitem(last=False)


def _gemini_cache_key(spoken: str) -> str:
    return hashlib.sha256(f"gemini:{GEMINI_TTS_MODEL}:{GEMINI_TTS_VOICE}:{spoken}".encode("utf-8")).hexdigest()


def _piper_cache_key(spoken: str) -> str:
    return hashlib.sha256(f"piper:{get_piper_voice_path().name}:{spoken}".encode("utf-8")).hexdigest()


async def synthesize_with_fallback_async(text: str) -> tuple[bytes | None, str, bool]:
    """Try separate-namespace cache -> Gemini TTS -> Piper TTS -> browser fallback.

    Deduplicates concurrent identical requests so only one upstream Gemini call runs.
    Returns (wav_bytes_or_none, engine_name, cache_hit).
    """
    spoken = clean_text_for_speech(text)
    if not spoken:
        return None, "browser", False

    gkey = _gemini_cache_key(spoken)
    cached = _cache_get(gkey)
    if cached is not None:
        logger.info("TTS cache HIT (gemini, bytes=%d)", len(cached[0]))
        return cached[0], cached[1], True

    # Deduplicate in-flight synthesis for identical text
    existing_fut = _inflight.get(gkey)
    if existing_fut is not None:
        wav, eng, _ = await asyncio.shield(existing_fut)
        return wav, eng, True

    loop = asyncio.get_running_loop()
    fut: asyncio.Future[tuple[bytes | None, str, bool]] = loop.create_future()
    _inflight[gkey] = fut

    try:
        if gemini_tts_available():
            wav = await synthesize_gemini_wav_async(spoken)
            if wav:
                _cache_put(gkey, (wav, "gemini"))
                res = (wav, "gemini", False)
                fut.set_result(res)
                return res

        # Separate namespace for Piper so fallback never poisons the Gemini cache
        if piper_available():
            pkey = _piper_cache_key(spoken)
            pcached = _cache_get(pkey)
            if pcached is not None:
                res = (pcached[0], "piper", True)
                fut.set_result(res)
                return res
            try:
                wav = await asyncio.to_thread(synthesize_wav, spoken)
                if wav:
                    _cache_put(pkey, (wav, "piper"))
                    res = (wav, "piper", False)
                    fut.set_result(res)
                    return res
            except Exception as exc:
                logger.warning("Piper TTS failed: %s", exc)

        res = (None, "browser", False)
        fut.set_result(res)
        return res
    except BaseException as exc:
        if not fut.done():
            fut.set_exception(exc)
        raise
    finally:
        _inflight.pop(gkey, None)


def synthesize_with_fallback(text: str) -> tuple[bytes | None, str]:
    """Synchronous helper kept for unit tests and scripts."""
    spoken = clean_text_for_speech(text)
    if not spoken:
        return None, "browser"

    gkey = _gemini_cache_key(spoken)
    cached = _cache_get(gkey)
    if cached is not None:
        return cached

    if gemini_tts_available():
        wav = synthesize_gemini_wav(spoken)
        if wav:
            _cache_put(gkey, (wav, "gemini"))
            return wav, "gemini"

    if piper_available():
        pkey = _piper_cache_key(spoken)
        pcached = _cache_get(pkey)
        if pcached is not None:
            return pcached
        try:
            wav = synthesize_wav(spoken)
            if wav:
                _cache_put(pkey, (wav, "piper"))
                return wav, "piper"
        except Exception as exc:
            logger.warning("Piper TTS failed: %s", exc)

    return None, "browser"
