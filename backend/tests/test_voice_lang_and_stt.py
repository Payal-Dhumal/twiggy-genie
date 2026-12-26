"""Tests for ultra-lightweight Hinglish language detector, language-aware TTS router, and pluggable STT."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.voice import lang_detect, stt, tts


def test_lang_detect_classifications_and_speed():
    en = lang_detect.detect_language("Please add a spicy veg dish under 300.")
    assert en.lang == "en"
    assert en.use_english_local_tts is True
    assert en.tts_locale == "en-IN"

    hg = lang_detect.detect_language("Bhai, please add paneer dosa bina peanuts ke.")
    assert hg.lang == "hinglish"
    assert hg.use_english_local_tts is False
    assert hg.tts_locale == "en-IN"

    hi_latn = lang_detect.detect_language("moongfali nahi chahiye sirf veg dikhao")
    assert hi_latn.lang == "hi-latn"
    assert hi_latn.use_english_local_tts is False
    assert hi_latn.tts_locale == "hi-IN"

    hi_dev = lang_detect.detect_language("मुझे पनीर डोसा चाहिए")
    assert hi_dev.lang == "hi"
    assert hi_dev.use_english_local_tts is False
    assert hi_dev.tts_locale == "hi-IN"

    hg_dev = lang_detect.detect_language("मुझे spicy paneer dosa under 300 चाहिए")
    assert hg_dev.lang == "hinglish"
    assert hg_dev.tts_locale == "hi-IN"

    # Benchmark: 1,000 detections should run way under 1s (< 1 ms each)
    t0 = time.monotonic()
    for _ in range(1000):
        lang_detect.detect_language("Bhai, 300 ke andar spicy veg food dikhao")
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    assert elapsed_ms < 500, f"Language detector too slow: {elapsed_ms:.1f} ms for 1000 calls"


@pytest.mark.asyncio
async def test_tts_routed_prefers_sarvam_and_falls_back_cleanly(monkeypatch):
    # 1. When Sarvam TTS is available, it is PRIMARY for both English and Hinglish
    monkeypatch.setenv("SARVAM_API_KEY", "test-sarvam-key")
    monkeypatch.setenv("TTS_PROVIDER", "sarvam")
    with patch.object(tts, "synthesize_sarvam_wav", return_value=b"RIFF_SARVAM") as mock_sarvam:
        wav, engine, hit, det = await tts.synthesize_routed_async("Haan, aapka order ready hai bhai!")
        assert wav == b"RIFF_SARVAM"
        assert engine == "sarvam"
        assert hit is False
        assert det.lang in ("hinglish", "hi-latn")
        mock_sarvam.assert_called()

    # 2. When Sarvam TTS FAILS and Cartesia is configured, falls back to Cartesia
    monkeypatch.setenv("CARTESIA_API_KEY", "test-cartesia-key")
    with patch.object(tts, "synthesize_sarvam_wav", side_effect=RuntimeError("sarvam down")):
        with patch.object(tts, "synthesize_cartesia_wav", return_value=b"RIFF_CARTESIA") as mock_cart:
            wav, engine, hit, det = await tts.synthesize_routed_async("Chaliye spicy dosa dekhte hain!")
            assert wav == b"RIFF_CARTESIA"
            assert engine == "cartesia"
            assert hit is False
            mock_cart.assert_called_once()

    # 3. When both Sarvam and Cartesia FAIL on Hinglish, falls back to browser speechSynthesis
    with patch.object(tts, "synthesize_sarvam_wav", side_effect=RuntimeError("sarvam down")):
        with patch.object(tts, "synthesize_cartesia_wav", side_effect=RuntimeError("cartesia down")):
            with patch.object(tts, "synthesize_with_fallback_async") as mock_eng:
                wav, engine, hit, det = await tts.synthesize_routed_async("Bilkul, main paneer dosa search kar rahi hoon!")
                assert wav is None
                assert engine == "browser"
                assert hit is False
                assert det.lang in ("hinglish", "hi-latn")
                mock_eng.assert_not_called()

    # 4. When neither Sarvam nor Cartesia is configured on pure English, falls back to mesm-tts
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("TTS_PROVIDER", raising=False)
    monkeypatch.delenv("CARTESIA_API_KEY", raising=False)
    with patch.object(tts, "synthesize_with_fallback_async", return_value=(b"RIFF", "mesm-tts", False)) as mock_eng:
        wav, engine, hit, det = await tts.synthesize_routed_async("Your order preview is ready to confirm.")
        assert wav == b"RIFF"
        assert engine == "mesm-tts"
        assert det.lang == "en"
        mock_eng.assert_called_once()

    # 5. force_lang="en-IN" forces Sarvam en-IN even if Indian dish names appear
    monkeypatch.setenv("SARVAM_API_KEY", "test-sarvam-key")
    monkeypatch.setenv("TTS_PROVIDER", "sarvam")
    with patch.object(tts, "synthesize_sarvam_wav", return_value=b"RIFF_EN") as mock_sarvam_en:
        wav, engine, _hit, _det = await tts.synthesize_routed_async(
            "Rasmalai costs 126 rupees and arrives in 35 mins.",
            force_lang="en-IN",
        )
        assert wav == b"RIFF_EN"
        assert engine == "sarvam"
        mock_sarvam_en.assert_called_once()
        assert mock_sarvam_en.call_args.kwargs["language_code"] == "en-IN"
        assert "35 minutes" in mock_sarvam_en.call_args.args[0]


def _make_loud_pcm(duration_s: float = 0.5, sample_rate: int = 16000) -> bytes:
    t = np.linspace(0, duration_s, int(sample_rate * duration_s), endpoint=False)
    wave_data = (0.3 * np.sin(2 * np.pi * 440 * t) * 32767).astype(np.int16)
    return wave_data.tobytes()


def test_stt_provider_sarvam_and_groq_with_local_fallback(monkeypatch):
    pcm = _make_loud_pcm()

    # 1. Sarvam success
    monkeypatch.setenv("STT_PROVIDER", "sarvam")
    monkeypatch.setenv("SARVAM_API_KEY", "test-sarvam-key")
    with patch.object(stt, "_transcribe_sarvam", return_value="peanut nahi chahiye"):
        assert stt.transcribe_pcm16(pcm, 16000) == "peanut nahi chahiye"

    # 2. Groq success
    monkeypatch.setenv("STT_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    with patch.object(stt, "_transcribe_groq", return_value="masala dosa under 300"):
        assert stt.transcribe_pcm16(pcm, 16000) == "masala dosa under 300"

    # 3. Sarvam failure falls back cleanly to local Faster-Whisper
    monkeypatch.setenv("STT_PROVIDER", "sarvam")
    fake_model = SimpleNamespace(
        transcribe=lambda *args, **kwargs: ([SimpleNamespace(text="local fallback")], None)
    )
    with patch.object(stt, "_transcribe_sarvam", side_effect=RuntimeError("network error")):
        with patch.object(stt, "get_whisper_model", return_value=fake_model):
            assert stt.transcribe_pcm16(pcm, 16000) == "local fallback"


def test_voice_status_reports_provider_and_lang_detector(monkeypatch):
    monkeypatch.setenv("STT_PROVIDER", "sarvam")
    monkeypatch.setenv("SARVAM_API_KEY", "test-sarvam-key")
    client = TestClient(create_app())
    r = client.get("/api/voice/status")
    assert r.status_code == 200
    data = r.json()
    assert data["stt_provider"] == "sarvam"
    assert data["stt_model"] == "saaras:v4"
    assert data["stt_mode"] == "codemix"
    assert data["tts_fallback"] in ("browser", "cartesia -> browser")
    assert data["lang_detector"] == "heuristic-hinglish-v1"


def test_stt_drops_punctuation_only_hallucinations():
    assert stt._sanitize_transcript("۔ ۔ ۔ ۔ ۔ ۔ ۔ ۔") == ""
    assert stt._sanitize_transcript("... --- !!!") == ""
    assert stt._sanitize_transcript("I want to eat something sweet.") == "I want to eat something sweet."
    assert stt._sanitize_transcript("मुझे पनीर डोसा चाहिए") == "मुझे पनीर डोसा चाहिए"
