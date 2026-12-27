"""Pluggable speech-to-text adapter for English & Hinglish.

Providers (`STT_PROVIDER` env var):
- `sarvam`: Sarvam Saaras (`translit` mode -> Romanized Hinglish, low latency, hosted)
- `groq`: Groq `whisper-large-v3-turbo` (multilingual, low latency, hosted)
- `local` (default fallback): CPU-friendly Faster-Whisper (`tiny.en`, int8, vad_filter=False)

Note: Hosted providers (`sarvam`, `groq`) send audio to a third party.
"""

from __future__ import annotations

import io
import logging
import os
import re
import threading
import wave
from typing import Any

import httpx

logger = logging.getLogger(__name__)

# Filter Whisper silence hallucinations made solely of punctuation/symbols (e.g. "۔ ۔ ۔ ۔")
_REAL_WORD_CHAR_RE = re.compile(r"[A-Za-z0-9\u0900-\u097F]")


def _sanitize_transcript(text: str) -> str:
    cleaned = (text or "").strip()
    if not cleaned or not _REAL_WORD_CHAR_RE.search(cleaned):
        return ""
    return cleaned

_lock = threading.Lock()
_model: Any | None = None
_model_name: str = os.getenv("WHISPER_MODEL", "base")
_DEFAULT_PROMPT = (
    "Twiggy food ordering: dosa, biryani, paneer, masala, chaat, idli, paratha, "
    "moongfali, peanut, dairy, doodh, gluten, soy, kaju, jain, veg, spicy, COD, UPI, haan, nahi."
)
_DEFAULT_KEYTERMS = [
    "Genie", "dosa", "biryani", "paneer", "masala", "chaat", "idli", "paratha",
    "rasmalai", "moongfali", "peanut", "dairy", "doodh", "gluten", "soy", "kaju",
    "jain", "veg", "non-veg", "spicy", "sweet", "COD", "UPI", "haan", "nahi",
]
_sarvam_client: Any | None = None
_sarvam_client_key: str = ""


def _get_sarvam_client(api_key: str) -> Any:
    global _sarvam_client, _sarvam_client_key
    if _sarvam_client is None or _sarvam_client_key != api_key:
        from sarvamai import SarvamAI

        _sarvam_client = SarvamAI(api_subscription_key=api_key)
        _sarvam_client_key = api_key
    return _sarvam_client


def _pcm16_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def get_whisper_model() -> Any:
    global _model
    if _model is None:
        with _lock:
            if _model is None:
                from faster_whisper import WhisperModel

                threads = max(1, min(4, os.cpu_count() or 2))
                try:
                    # Prefer local cache to avoid ~15s HuggingFace metadata check on cold start
                    _model = WhisperModel(
                        _model_name,
                        device="cpu",
                        compute_type="int8",
                        cpu_threads=threads,
                        local_files_only=True,
                    )
                except Exception:
                    _model = WhisperModel(
                        _model_name,
                        device="cpu",
                        compute_type="int8",
                        cpu_threads=threads,
                    )
    return _model


def get_stt_provider() -> str:
    env_p = os.getenv("STT_PROVIDER", "").strip().lower()
    if env_p:
        return env_p
    if os.getenv("SARVAM_API_KEY", "").strip():
        return "sarvam"
    return "local"


def get_sarvam_stt_model() -> str:
    return os.getenv("SARVAM_STT_MODEL", "saaras:v4").strip() or "saaras:v4"


def get_sarvam_stt_mode() -> str:
    return os.getenv("SARVAM_STT_MODE", "codemix").strip() or "codemix"


def _transcribe_sarvam(wav_bytes: bytes, api_key: str, *, mode: str | None = None) -> str:
    """Sarvam Saaras v4 STT (`mode=codemix` handles Hindi, English, and Hinglish seamlessly)."""
    model = get_sarvam_stt_model()
    use_mode = mode or get_sarvam_stt_mode()
    client = _get_sarvam_client(api_key)
    resp = client.speech_to_text.transcribe(
        file=("utterance.wav", wav_bytes, "audio/wav"),
        model=model,
        language_code="unknown",
        mode=use_mode,
        keyterms=_DEFAULT_KEYTERMS,
    )
    text = str(getattr(resp, "transcript", "") or "").strip()
    return _sanitize_transcript(text)


def _local_whisper_installed() -> bool:
    import importlib.util

    return (
        importlib.util.find_spec("faster_whisper") is not None
        and importlib.util.find_spec("numpy") is not None
    )


def stt_available() -> bool:
    provider = get_stt_provider()
    if provider == "sarvam" and os.getenv("SARVAM_API_KEY", "").strip():
        return True
    if provider == "groq" and os.getenv("GROQ_API_KEY", "").strip():
        return True
    return _local_whisper_installed()


def _transcribe_groq(wav_bytes: bytes, api_key: str, *, prompt: str = _DEFAULT_PROMPT) -> str:
    """Groq hosted Whisper (`whisper-large-v3-turbo`) with food-term prompt biasing."""
    url = os.getenv("GROQ_STT_URL", "https://api.groq.com/openai/v1/audio/transcriptions").strip()
    model = os.getenv("GROQ_STT_MODEL", "whisper-large-v3-turbo").strip()
    with httpx.Client(timeout=8.0) as client:
        resp = client.post(
            url,
            headers={"Authorization": f"Bearer {api_key}"},
            files={"file": ("utterance.wav", wav_bytes, "audio/wav")},
            data={"model": model, "prompt": prompt, "temperature": "0"},
        )
        resp.raise_for_status()
        data = resp.json() or {}
        return str(data.get("text") or "").strip()


def transcribe_pcm16(pcm_bytes: bytes, sample_rate: int = 16000) -> str:
    """Transcribe raw mono 16-bit PCM audio bytes using configured STT_PROVIDER with local fallback.

    Passes a float32 numpy array directly for local Faster-Whisper to avoid PyAV decoding
    incompatibilities (e.g. av>=19 removing metadata_errors) and skip WAV/FFmpeg overhead.
    """
    if not pcm_bytes or len(pcm_bytes) < sample_rate // 2:  # < 0.25s audio
        return ""
    import array
    import math

    trimmed = pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)]
    samples = array.array("h")
    samples.frombytes(trimmed)
    n_samples = len(samples)
    if n_samples == 0:
        return ""

    # Quick RMS check in stdlib to skip pure silence without requiring numpy for hosted STT
    mean_sq = sum((s / 32768.0) ** 2 for s in samples) / float(n_samples)
    rms = math.sqrt(mean_sq)
    if rms < 0.005:
        logger.info("STT skipped: near-silence audio (rms=%.5f, duration=%.2fs)", rms, n_samples / float(sample_rate))
        return ""

    provider = get_stt_provider()
    if provider == "sarvam":
        api_key = os.getenv("SARVAM_API_KEY", "").strip()
        if api_key:
            try:
                wav_bytes = _pcm16_to_wav_bytes(trimmed, sample_rate=sample_rate)
                text = _transcribe_sarvam(wav_bytes, api_key)
                logger.info("STT [sarvam] transcribed: %r", text)
                return text
            except Exception as exc:
                logger.warning("Sarvam STT failed, falling back to local: %s", exc)
    elif provider == "groq":
        api_key = os.getenv("GROQ_API_KEY", "").strip()
        if api_key:
            try:
                wav_bytes = _pcm16_to_wav_bytes(trimmed, sample_rate=sample_rate)
                text = _transcribe_groq(wav_bytes, api_key)
                logger.info("STT [groq] transcribed: %r", text)
                return text
            except Exception as exc:
                logger.warning("Groq STT failed, falling back to local: %s", exc)

    # Local fallback: Faster-Whisper (only when installed)
    if not _local_whisper_installed():
        raise RuntimeError(
            "Speech recognition is temporarily unavailable. Please try speaking again in a moment."
        )
    import numpy as np

    audio = np.frombuffer(trimmed, dtype=np.int16).astype(np.float32) / 32768.0
    if sample_rate != 16000 and len(audio) > 1:
        duration = len(audio) / float(sample_rate)
        target_len = max(1, int(round(duration * 16000)))
        audio = np.interp(
            np.linspace(0, len(audio) - 1, num=target_len),
            np.arange(len(audio)),
            audio,
        ).astype(np.float32)

    model = get_whisper_model()
    is_english_only = _model_name.lower().endswith(".en")
    env_lang = os.getenv("WHISPER_LANGUAGE", "").strip()
    transcribe_lang = "en" if is_english_only else (env_lang or None)
    segments, info = model.transcribe(
        audio,
        language=transcribe_lang,
        beam_size=1,
        best_of=1,
        temperature=0.0,
        condition_on_previous_text=False,
        initial_prompt=None if is_english_only else _DEFAULT_PROMPT,
        # Client already gates audio with RMS speech detection; Silero vad_filter=True
        # was stripping short utterances to empty text before reaching the LLM.
        vad_filter=False,
    )
    text = " ".join(seg.text.strip() for seg in segments if seg.text and seg.text.strip())
    raw_result = text.strip()
    result = _sanitize_transcript(raw_result)
    detected_lang = getattr(info, "language", transcribe_lang or "auto")
    if raw_result and not result:
        logger.info("STT [local:%s lang=%s] dropped punctuation-only hallucination: %r", _model_name, detected_lang, raw_result[:60])
        return ""
    logger.info(
        "STT [local:%s lang=%s] transcribed (%.2fs, rms=%.4f): %r",
        _model_name,
        detected_lang,
        len(audio) / 16000.0,
        rms,
        result,
    )
    return result
