"""CPU-friendly Faster-Whisper speech-to-text adapter (lazy-loaded for 8 GB RAM)."""

from __future__ import annotations

import io
import os
import threading
import wave
from typing import Any

_lock = threading.Lock()
_model: Any | None = None
_model_name: str = os.getenv("WHISPER_MODEL", "tiny.en")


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

                _model = WhisperModel(
                    _model_name,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=max(1, min(4, os.cpu_count() or 2)),
                )
    return _model


def stt_available() -> bool:
    try:
        import faster_whisper  # noqa: F401

        return True
    except ImportError:
        return False


def transcribe_pcm16(pcm_bytes: bytes, sample_rate: int = 16000) -> str:
    """Transcribe raw mono 16-bit PCM audio bytes using Faster-Whisper on CPU."""
    if not pcm_bytes or len(pcm_bytes) < sample_rate // 2:  # < 0.25s audio
        return ""
    wav_bytes = _pcm16_to_wav_bytes(pcm_bytes, sample_rate=sample_rate)
    model = get_whisper_model()
    segments, _info = model.transcribe(
        io.BytesIO(wav_bytes),
        language="en",
        beam_size=1,
        vad_filter=True,
    )
    text = " ".join(seg.text.strip() for seg in segments if seg.text and seg.text.strip())
    return text.strip()
