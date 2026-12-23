"""CPU-friendly Faster-Whisper speech-to-text adapter (lazy-loaded for 8 GB RAM)."""

from __future__ import annotations

import io
import logging
import os
import threading
import wave
from typing import Any

logger = logging.getLogger(__name__)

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


def stt_available() -> bool:
    try:
        import faster_whisper  # noqa: F401

        return True
    except ImportError:
        return False


def transcribe_pcm16(pcm_bytes: bytes, sample_rate: int = 16000) -> str:
    """Transcribe raw mono 16-bit PCM audio bytes using Faster-Whisper on CPU.

    Passes a float32 numpy array directly to avoid PyAV decoding incompatibilities
    (e.g. av>=19 removing metadata_errors) and skip WAV/FFmpeg overhead.
    """
    if not pcm_bytes or len(pcm_bytes) < sample_rate // 2:  # < 0.25s audio
        return ""
    import numpy as np

    # Ensure even byte length for int16 view
    trimmed = pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)]
    audio = np.frombuffer(trimmed, dtype=np.int16).astype(np.float32) / 32768.0

    # Resample linearly if caller sent a non-16kHz rate
    if sample_rate != 16000 and len(audio) > 1:
        duration = len(audio) / float(sample_rate)
        target_len = max(1, int(round(duration * 16000)))
        audio = np.interp(
            np.linspace(0, len(audio) - 1, num=target_len),
            np.arange(len(audio)),
            audio,
        ).astype(np.float32)

    # Quick RMS check to skip pure silence without dropping short real speech
    rms = float(np.sqrt(np.mean(audio * audio)))
    if rms < 0.005:
        logger.info("STT skipped: near-silence audio (rms=%.5f, duration=%.2fs)", rms, len(audio) / 16000.0)
        return ""

    model = get_whisper_model()
    segments, _info = model.transcribe(
        audio,
        language="en",
        beam_size=1,
        best_of=1,
        temperature=0.0,
        condition_on_previous_text=False,
        # Client already gates audio with RMS speech detection; Silero vad_filter=True
        # was stripping short utterances to empty text before reaching the LLM.
        vad_filter=False,
    )
    text = " ".join(seg.text.strip() for seg in segments if seg.text and seg.text.strip())
    result = text.strip()
    logger.info("STT transcribed (%.2fs, rms=%.4f): %r", len(audio) / 16000.0, rms, result)
    return result
