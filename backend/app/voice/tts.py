"""Local-first TTS adapter: mesm-tts (3.4 MB ONNX CPU) primary -> Piper -> browser fallback.

Features:
- Instant local CPU synthesis via mesmertech/mesm-tts (no cloud latency, no API key needed)
- Fallback chain: mesm-tts -> Piper TTS -> browser speechSynthesis
- Bounded in-memory LRU cache (64 entries) with separate namespaces per engine
- In-flight request deduplication (no duplicate concurrent synthesis)
- Clean text normalization (markdown, IDs, emojis, currency, underscores)
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import importlib.util
import io
import logging
import os
import re
import threading
import wave
from collections import OrderedDict
from pathlib import Path
from typing import Any

from backend.app.config import ROOT_DIR
from backend.app.voice.lang_detect import LangDetection, detect_language

logger = logging.getLogger(__name__)

_mesm_lock = threading.Lock()
_mesm_instance: Any | None = None
_mesm_load_failed = False

_piper_lock = threading.Lock()
_voice: Any | None = None
_checked_path: str | None = None

# Bounded in-memory TTS cache (max 64 entries)
_tts_cache_lock = threading.Lock()
_tts_cache: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
_TTS_CACHE_MAX = 64

# In-flight deduplication for concurrent identical requests
_inflight: dict[str, asyncio.Future[tuple[bytes | None, str, bool]]] = {}

DEFAULT_MESM_DIR = ROOT_DIR / "models" / "mesm_tts"
MESM_VOICE = os.getenv("MESM_TTS_VOICE", "heart")
MESM_MODEL = os.getenv("MESM_TTS_MODEL", "v2f")
MESM_SAMPLE_RATE = 24000

DEFAULT_VOICE_PATH = ROOT_DIR / "models" / "piper" / "en_US-lessac-medium.onnx"

_EMOJI_RE = re.compile(
    "["
    "\U0001f300-\U0001faff"
    "\U00002600-\U000027bf"
    "\U0000fe0f"
    "]+",
    flags=re.UNICODE,
)


def get_mesm_dir() -> Path:
    env_dir = os.getenv("MESM_TTS_DIR", "").strip()
    return Path(env_dir) if env_dir else DEFAULT_MESM_DIR


def mesm_tts_available() -> bool:
    if _mesm_load_failed:
        return False
    d = get_mesm_dir()
    if not (d / "tts.py").exists() or not (d / "tokenizer.json").exists():
        return False
    try:
        import misaki  # noqa: F401
        import onnxruntime  # noqa: F401

        return True
    except ImportError:
        return False


def get_mesm_tts() -> Any | None:
    global _mesm_instance, _mesm_load_failed
    if _mesm_instance is not None:
        return _mesm_instance
    if _mesm_load_failed:
        return None
    d = get_mesm_dir()
    tts_py = d / "tts.py"
    if not tts_py.exists():
        return None
    with _mesm_lock:
        if _mesm_instance is not None:
            return _mesm_instance
        try:
            spec = importlib.util.spec_from_file_location("mesm_tts_runtime", str(tts_py))
            if spec is None or spec.loader is None:
                _mesm_load_failed = True
                return None
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            threads = max(1, min(4, os.cpu_count() or 2))
            model_arg = MESM_MODEL if MESM_VOICE == "heart" else None
            _mesm_instance = mod.MesmTTS(voice=MESM_VOICE, model=model_arg, threads=threads)
            logger.info("Loaded mesm-tts voice=%s model=%s threads=%d", MESM_VOICE, model_arg, threads)
            return _mesm_instance
        except Exception as exc:
            _mesm_load_failed = True
            logger.warning("Failed to load mesm-tts: %s", exc)
            return None


def _float32_to_wav_bytes(audio: Any, sample_rate: int = MESM_SAMPLE_RATE) -> bytes:
    import numpy as np

    pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).round().astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def synthesize_mesm_wav(text: str) -> bytes | None:
    """Synthesize speech locally using mesm-tts on CPU (returns WAV bytes)."""
    spoken = clean_text_for_speech(text)
    if not spoken:
        return None
    engine = get_mesm_tts()
    if engine is None:
        return None
    try:
        audio = engine.synth(spoken, speed=1.0)
        if audio is None or len(audio) == 0:
            return None
        return _float32_to_wav_bytes(audio, sample_rate=MESM_SAMPLE_RATE)
    except Exception as exc:
        logger.warning("mesm-tts synthesis failed: %s", exc)
        return None


def get_piper_voice_path() -> Path:
    env_path = os.getenv("PIPER_VOICE_PATH", "").strip()
    if env_path:
        return Path(env_path)
    return DEFAULT_VOICE_PATH


def clean_text_for_speech(text: str) -> str:
    """Normalize text for natural TTS narration (markdown, IDs, emojis, symbols)."""
    if not text:
        return ""
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"__([^_]+)__", r"\1", cleaned)
    cleaned = re.sub(r"\*([^*\n]+)\*", r"\1", cleaned)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"^\s*#{1,6}\s+", "", cleaned, flags=re.M)
    cleaned = re.sub(r"^\s*(?:\d+\.|[-*•])\s+", "", cleaned, flags=re.M)
    cleaned = re.sub(r"\(\s*(?:dish|restaurant|id)?\s*[RD]\d{3,4}\s*\)", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\b[RD]\d{3,4}\b", "", cleaned)
    has_devanagari = bool(re.search(r"[\u0900-\u097F]", cleaned))
    if has_devanagari:
        cleaned = re.sub(r"₹\s*(\d+(?:,\d+)*(?:\.\d+)?)", r"\1 रुपये", cleaned)
        cleaned = cleaned.replace("₹", " रुपये ")
        cleaned = re.sub(r"\bmins?\b", "मिनट", cleaned, flags=re.I)
    else:
        cleaned = re.sub(r"₹\s*(\d+(?:,\d+)*(?:\.\d+)?)", r"\1 rupees", cleaned)
        cleaned = cleaned.replace("₹", " rupees ")
        cleaned = re.sub(r"\bmins?\b", "minutes", cleaned, flags=re.I)
    cleaned = cleaned.replace("_", " ")
    cleaned = cleaned.replace("×", " ")
    cleaned = _EMOJI_RE.sub(" ", cleaned)
    cleaned = re.sub(r"[*_`#]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _split_into_chunks(text: str, max_chars: int = 360) -> list[str]:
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
            for w in sent.split():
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


_sarvam_tts_lock = threading.Lock()
_sarvam_tts_client: Any | None = None
_sarvam_tts_key: str = ""


def sarvam_tts_available() -> bool:
    provider = os.getenv("TTS_PROVIDER", "").strip().lower()
    if provider and provider not in ("sarvam", "cartesia"):
        return False
    if not os.getenv("SARVAM_API_KEY", "").strip():
        return False
    try:
        import sarvamai  # noqa: F401

        return True
    except ImportError:
        return False


def get_sarvam_tts_model() -> str:
    return os.getenv("SARVAM_TTS_MODEL", "bulbul:v4-flash").strip() or "bulbul:v4-flash"


def get_sarvam_tts_speaker() -> str:
    return os.getenv("SARVAM_TTS_SPEAKER", "simran_enhi_companion").strip() or "simran_enhi_companion"


def _get_sarvam_tts_client(api_key: str) -> Any:
    global _sarvam_tts_client, _sarvam_tts_key
    with _sarvam_tts_lock:
        if _sarvam_tts_client is None or _sarvam_tts_key != api_key:
            from sarvamai import SarvamAI

            _sarvam_tts_client = SarvamAI(api_subscription_key=api_key)
            _sarvam_tts_key = api_key
        return _sarvam_tts_client


def _sarvam_cache_key(spoken: str, language_code: str) -> str:
    return hashlib.sha256(
        f"sarvam:{get_sarvam_tts_model()}:{get_sarvam_tts_speaker()}:{language_code}:{spoken}".encode("utf-8")
    ).hexdigest()


def synthesize_sarvam_wav(text: str, *, language_code: str = "en-IN") -> bytes | None:
    """Synthesize speech using Sarvam Bulbul v4 Flash (primary for Hindi, English & Hinglish)."""
    api_key = os.getenv("SARVAM_API_KEY", "").strip()
    if not api_key:
        return None
    spoken = clean_text_for_speech(text)
    if not spoken:
        return None
    client = _get_sarvam_tts_client(api_key)
    model = get_sarvam_tts_model()
    speaker = get_sarvam_tts_speaker()
    resp = client.text_to_speech.convert(
        text=spoken,
        language_code=language_code,
        model=model,
        speaker=speaker,
        output_audio_codec="wav",
        enable_preprocessing=True,
    )
    audios = getattr(resp, "audios", None) or []
    if not audios:
        return None
    return base64.b64decode(audios[0])


TTS_ERROR_MESSAGE = "There is an error in the TTS model. Please switch to chat mode."

_WELCOME_DIR = Path(__file__).resolve().parent / "welcome"
_welcome_lock = threading.Lock()
_welcome_cache: list[tuple[str, bytes]] | None = None
_welcome_idx = 0


def get_welcome_clip() -> tuple[str, bytes] | None:
    """Return a prerecorded `(text, wav_bytes)` welcome greeting without calling TTS."""
    global _welcome_cache, _welcome_idx
    import json

    with _welcome_lock:
        if _welcome_cache is None:
            clips: list[tuple[str, bytes]] = []
            manifest_path = _WELCOME_DIR / "manifest.json"
            if manifest_path.exists():
                try:
                    entries = json.loads(manifest_path.read_text(encoding="utf-8"))
                    for entry in entries:
                        fname = str(entry.get("file") or "")
                        text = str(entry.get("text") or "").strip()
                        wav_path = _WELCOME_DIR / fname
                        if fname and text and wav_path.exists():
                            data = wav_path.read_bytes()
                            if data:
                                clips.append((text, data))
                except Exception as exc:
                    logger.warning("Failed to load welcome clips manifest: %s", exc)
            _welcome_cache = clips
        if not _welcome_cache:
            return None
        idx = _welcome_idx % len(_welcome_cache)
        _welcome_idx = idx + 1
        return _welcome_cache[idx]


_FILLERS_DIR = Path(__file__).resolve().parent / "fillers"
_filler_lock = threading.Lock()
_filler_cache: dict[str, list[bytes]] = {}
_filler_idx: dict[str, int] = {"en": 0, "hi": 0}


def get_filler_wav(lang: str = "en") -> bytes | None:
    """Return a prerecorded Cartesia filler WAV clip matching the turn language."""
    bucket = "hi" if (lang or "").lower().startswith("hi") or lang == "hinglish" else "en"
    with _filler_lock:
        if bucket not in _filler_cache:
            clips: list[bytes] = []
            if _FILLERS_DIR.exists():
                for wav_path in sorted(_FILLERS_DIR.glob(f"{bucket}_*.wav")):
                    try:
                        data = wav_path.read_bytes()
                        if data:
                            clips.append(data)
                    except OSError:
                        pass
            _filler_cache[bucket] = clips
        clips = _filler_cache[bucket]
        if not clips and bucket != "en":
            return get_filler_wav("en")
        if not clips:
            return None
        idx = _filler_idx.get(bucket, 0) % len(clips)
        _filler_idx[bucket] = idx + 1
        return clips[idx]


def cartesia_tts_available() -> bool:
    provider = os.getenv("TTS_PROVIDER", "").strip().lower()
    if provider and provider not in ("cartesia", "sarvam"):
        return False
    return bool(os.getenv("CARTESIA_API_KEY", "").strip())


def get_cartesia_tts_model() -> str:
    return os.getenv("CARTESIA_TTS_MODEL", "sonic-3.6").strip() or "sonic-3.6"


def get_cartesia_voice_id() -> str:
    return os.getenv("CARTESIA_VOICE_ID", "db6b0ed5-d5d3-463d-ae85-518a07d3c2b4").strip()


def _cartesia_cache_key(spoken: str, language_code: str) -> str:
    return hashlib.sha256(
        f"cartesia:{get_cartesia_tts_model()}:{get_cartesia_voice_id()}:{language_code}:{spoken}".encode("utf-8")
    ).hexdigest()


def synthesize_cartesia_wav(text: str, *, language_code: str = "en") -> bytes | None:
    """Synthesize speech using Cartesia Sonic (/tts/bytes) as fallback after Sarvam."""
    api_key = os.getenv("CARTESIA_API_KEY", "").strip()
    if not api_key:
        return None
    spoken = clean_text_for_speech(text)
    if not spoken:
        return None
    import httpx

    api_version = os.getenv("CARTESIA_VERSION", "2026-08-14").strip()
    payload: dict[str, Any] = {
        "model_id": get_cartesia_tts_model(),
        "transcript": spoken,
        "voice": {"mode": "id", "id": get_cartesia_voice_id()},
        "language": "hi" if language_code.startswith("hi") else "en",
        "output_format": {
            "container": "wav",
            "encoding": "pcm_s16le",
            "sample_rate": 24000,
        },
    }
    with httpx.Client(timeout=10.0) as client:
        resp = client.post(
            "https://api.cartesia.ai/tts/bytes",
            headers={
                "Cartesia-Version": api_version,
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        resp.raise_for_status()
        if not resp.content:
            return None
        return resp.content


def preferred_tts_engine() -> str:
    provider = os.getenv("TTS_PROVIDER", "").strip().lower()
    if provider == "sarvam" and sarvam_tts_available():
        return "sarvam"
    if cartesia_tts_available():
        return "cartesia"
    if sarvam_tts_available():
        return "sarvam"
    if mesm_tts_available():
        return "mesm-tts"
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


def _mesm_cache_key(spoken: str) -> str:
    return hashlib.sha256(f"mesm:{MESM_VOICE}:{MESM_MODEL}:{spoken}".encode("utf-8")).hexdigest()


def _piper_cache_key(spoken: str) -> str:
    return hashlib.sha256(f"piper:{get_piper_voice_path().name}:{spoken}".encode("utf-8")).hexdigest()


async def synthesize_with_fallback_async(text: str) -> tuple[bytes | None, str, bool]:
    """Try cache -> mesm-tts (local CPU ONNX) -> Piper TTS -> browser fallback."""
    spoken = clean_text_for_speech(text)
    if not spoken:
        return None, "browser", False

    mkey = _mesm_cache_key(spoken)
    cached = _cache_get(mkey)
    if cached is not None:
        logger.info("TTS cache HIT (mesm-tts, bytes=%d)", len(cached[0]))
        return cached[0], cached[1], True

    existing_fut = _inflight.get(mkey)
    if existing_fut is not None:
        wav, eng, _ = await asyncio.shield(existing_fut)
        return wav, eng, True

    loop = asyncio.get_running_loop()
    fut: asyncio.Future[tuple[bytes | None, str, bool]] = loop.create_future()
    _inflight[mkey] = fut

    try:
        if mesm_tts_available():
            wav = await asyncio.to_thread(synthesize_mesm_wav, spoken)
            if wav:
                _cache_put(mkey, (wav, "mesm-tts"))
                res = (wav, "mesm-tts", False)
                fut.set_result(res)
                return res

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
        _inflight.pop(mkey, None)


async def _synthesize_cloud_tts_async(
    spoken: str,
    lang_code: str,
    det: LangDetection,
) -> tuple[bytes | None, str, bool]:
    """Try cloud TTS strictly in priority order: Cartesia PRIMARY -> Sarvam FALLBACK.

    Respects explicit `TTS_PROVIDER=sarvam` when configured (Sarvam primary -> Cartesia fallback).
    """
    provider = os.getenv("TTS_PROVIDER", "").strip().lower()
    c_lang = "hi" if lang_code == "hi-IN" else "en"

    async def _try_cartesia() -> tuple[bytes | None, str, bool] | None:
        if not cartesia_tts_available():
            return None
        ckey = _cartesia_cache_key(spoken, c_lang)
        ccached = _cache_get(ckey)
        if ccached is not None:
            logger.info("TTS cache HIT (cartesia, bytes=%d)", len(ccached[0]))
            return ccached[0], ccached[1], True
        try:
            wav = await asyncio.to_thread(synthesize_cartesia_wav, spoken, language_code=c_lang)
            if wav:
                _cache_put(ckey, (wav, "cartesia"))
                return wav, "cartesia", False
            logger.warning("Cartesia TTS returned empty audio")
        except Exception as exc:
            logger.warning("Cartesia TTS failed: %s", exc)
        return None

    async def _try_sarvam() -> tuple[bytes | None, str, bool] | None:
        if not sarvam_tts_available():
            return None
        skey = _sarvam_cache_key(spoken, lang_code)
        cached = _cache_get(skey)
        if cached is not None:
            logger.info("TTS cache HIT (sarvam, bytes=%d)", len(cached[0]))
            return cached[0], cached[1], True
        try:
            wav = await asyncio.to_thread(synthesize_sarvam_wav, spoken, language_code=lang_code)
            if wav:
                _cache_put(skey, (wav, "sarvam"))
                return wav, "sarvam", False
            logger.warning("Sarvam TTS returned empty audio")
        except Exception as exc:
            logger.warning("Sarvam TTS failed: %s", exc)
        return None

    order = (_try_sarvam, _try_cartesia) if provider == "sarvam" else (_try_cartesia, _try_sarvam)
    for attempt in order:
        res = await attempt()
        if res is not None:
            return res
    return None, "error", False


async def synthesize_voice_tts_async(
    text: str,
    *,
    force_lang: str | None = None,
) -> tuple[bytes | None, str, bool, LangDetection]:
    """Strict voice-mode TTS: Cartesia PRIMARY -> Sarvam FALLBACK.

    Never falls back to robotic browser/local TTS; returns engine="error" if both fail
    so the UI can cleanly instruct the user to switch to chat mode.
    """
    spoken = clean_text_for_speech(text)
    det = detect_language(spoken)
    if not spoken:
        return None, "error", False, det

    if force_lang and force_lang.lower().startswith("en"):
        lang_code = "en-IN"
    elif force_lang and force_lang.lower().startswith("hi"):
        lang_code = "hi-IN"
    else:
        lang_code = "hi-IN" if det.lang in ("hi", "hi-latn", "hinglish") else "en-IN"

    wav, engine, cache_hit = await _synthesize_cloud_tts_async(spoken, lang_code, det)
    return wav, engine, cache_hit, det


async def synthesize_routed_async(
    text: str,
    *,
    force_lang: str | None = None,
) -> tuple[bytes | None, str, bool, LangDetection]:
    """Primary: Cartesia Sonic-3.6 -> Secondary: Sarvam Bulbul v4 Flash -> local/browser fallback."""
    spoken = clean_text_for_speech(text)
    det = detect_language(spoken)
    if not spoken:
        return None, "browser", False, det

    if force_lang and force_lang.lower().startswith("en"):
        lang_code = "en-IN"
    elif force_lang and force_lang.lower().startswith("hi"):
        lang_code = "hi-IN"
    else:
        lang_code = "hi-IN" if det.lang in ("hi", "hi-latn", "hinglish") else "en-IN"

    wav, engine, cache_hit = await _synthesize_cloud_tts_async(spoken, lang_code, det)
    if wav:
        return wav, engine, cache_hit, det

    # Local / Browser fallback (used only outside strict voice-mode error contract)
    if not det.use_english_local_tts:
        logger.info("TTS fallback to browser (%s, lang=%s, conf=%.2f)", det.tts_locale, det.lang, det.confidence)
        return None, "browser", False, det
    wav, engine, cache_hit = await synthesize_with_fallback_async(spoken)
    return wav, engine, cache_hit, det


def synthesize_with_fallback(text: str) -> tuple[bytes | None, str]:
    """Synchronous helper kept for unit tests and scripts."""
    spoken = clean_text_for_speech(text)
    if not spoken:
        return None, "browser"

    mkey = _mesm_cache_key(spoken)
    cached = _cache_get(mkey)
    if cached is not None:
        return cached

    if mesm_tts_available():
        wav = synthesize_mesm_wav(spoken)
        if wav:
            _cache_put(mkey, (wav, "mesm-tts"))
            return wav, "mesm-tts"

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
