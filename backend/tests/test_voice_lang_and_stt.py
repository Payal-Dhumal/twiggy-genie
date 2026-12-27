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
    assert hg.tts_locale == "hi-IN"

    # Noisy STT secondary confidences must NOT flip English/ambiguous text to Hindi/Hinglish
    noisy_stt = [
        {"language": "en", "confidence": 0.99},
        {"language": "hi", "confidence": 0.947},
        {"language": "mr", "confidence": 0.922},
    ]
    amb = lang_detect.detect_language("anything sweet.", stt_languages=noisy_stt)
    assert amb.lang == "en"
    assert amb.tts_locale == "en-IN"

    # Explicit language switch requests always take precedence
    assert lang_detect.detect_language("Hindi me bolo.").lang == "hi"
    assert lang_detect.detect_language("Please speak in Hindi.").lang == "hi"
    assert lang_detect.detect_language("हिंदी में बोलो।").lang == "hi"
    assert lang_detect.detect_language("English me bolo.").lang == "en"
    assert lang_detect.detect_language("Can you speak in English?").lang == "en"
    assert lang_detect.detect_language("use this card.").lang == "en"
    assert lang_detect.detect_language("I see your saved card 'Payal' ending in 4242. Do you want to use that card for ₹126?").lang == "en"
    assert lang_detect.detect_language("फुललं चांगलं पण मी इंग्लिश बोलते.").lang == "en"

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

    # 3. Sarvam failure falls back cleanly to local Faster-Whisper when Cartesia is not configured
    monkeypatch.setenv("STT_PROVIDER", "sarvam")
    monkeypatch.delenv("CARTESIA_API_KEY", raising=False)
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
    assert data["tts_fallback"] in ("browser", "cartesia", "sarvam", "none", "cartesia -> browser")
    assert data["lang_detector"] == "heuristic-hinglish-v1"


def test_stt_drops_punctuation_only_hallucinations():
    assert stt._sanitize_transcript("۔ ۔ ۔ ۔ ۔ ۔ ۔ ۔") == ""
    assert stt._sanitize_transcript("... --- !!!") == ""
    assert stt._sanitize_transcript("I want to eat something sweet.") == "I want to eat something sweet."
    assert stt._sanitize_transcript("मुझे पनीर डोसा चाहिए") == "मुझे पनीर डोसा चाहिए"


@pytest.mark.asyncio
async def test_cartesia_forced_stt_and_tts(monkeypatch):
    pcm = _make_loud_pcm()
    monkeypatch.setenv("SARVAM_API_KEY", "test-sarvam-key")
    monkeypatch.setenv("CARTESIA_API_KEY", "test-cartesia-key")
    monkeypatch.setenv("STT_PROVIDER", "cartesia")
    monkeypatch.setenv("TTS_PROVIDER", "cartesia")

    # STT directly uses Cartesia and does not call Sarvam
    with patch.object(stt, "_transcribe_sarvam") as mock_s_stt:
        with patch.object(stt, "_transcribe_cartesia_pcm", return_value=("one masala dosa please", [{"language": "en", "confidence": 1.0}])) as mock_c_stt:
            assert stt.transcribe_pcm16(pcm, 16000) == "one masala dosa please"
            mock_c_stt.assert_called_once()
            mock_s_stt.assert_not_called()

    # TTS prefers Cartesia as primary (with Sarvam kept available as fallback) and does not call Sarvam when Cartesia succeeds
    assert tts.sarvam_tts_available() is True
    assert tts.preferred_tts_engine() == "cartesia"
    with patch.object(tts, "synthesize_sarvam_wav") as mock_s_tts:
        with patch.object(tts, "synthesize_cartesia_wav", return_value=b"RIFF_CART_FORCED") as mock_c_tts:
            wav, engine, hit, _det = await tts.synthesize_routed_async("Cartesia test message.")
            assert wav == b"RIFF_CART_FORCED"
            assert engine == "cartesia"
            assert hit is False
            mock_c_tts.assert_called_once()
            mock_s_tts.assert_not_called()

    # /api/voice/status accurately reports Cartesia for both STT and TTS
    client = TestClient(create_app())
    r = client.get("/api/voice/status")
    assert r.status_code == 200
    data = r.json()
    assert data["stt_provider"] == "cartesia"
    assert data["stt_engine"] == "cartesia"
    assert data["stt_model"] == "ink-2"
    assert data["tts_engine"] == "cartesia"
    assert data["tts_fallback"] in ("sarvam", "none")


@pytest.mark.asyncio
async def test_cartesia_primary_sarvam_fallback_and_strict_error(monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "cartesia")
    monkeypatch.setenv("CARTESIA_API_KEY", "test-cartesia-key")
    monkeypatch.setenv("SARVAM_API_KEY", "test-sarvam-key")

    # 1. Cartesia primary succeeds -> Sarvam not called
    with patch.object(tts, "synthesize_sarvam_wav") as mock_s:
        with patch.object(tts, "synthesize_cartesia_wav", return_value=b"RIFF_C_PRIMARY") as mock_c:
            wav, engine, _hit, _det = await tts.synthesize_voice_tts_async("Unique cartesia primary test.")
            assert wav == b"RIFF_C_PRIMARY"
            assert engine == "cartesia"
            mock_c.assert_called_once()
            mock_s.assert_not_called()

    # 2. Cartesia fails -> falls back to Sarvam
    with patch.object(tts, "synthesize_cartesia_wav", side_effect=RuntimeError("cartesia down")):
        with patch.object(tts, "synthesize_sarvam_wav", return_value=b"RIFF_S_FALLBACK") as mock_s:
            wav, engine, _hit, _det = await tts.synthesize_voice_tts_async("Unique sarvam fallback test.")
            assert wav == b"RIFF_S_FALLBACK"
            assert engine == "sarvam"
            mock_s.assert_called_once()

    # 3. Both fail -> returns strict error (no browser/local fallback)
    with patch.object(tts, "synthesize_cartesia_wav", side_effect=RuntimeError("cartesia down")):
        with patch.object(tts, "synthesize_sarvam_wav", side_effect=RuntimeError("sarvam down")):
            wav, engine, _hit, _det = await tts.synthesize_voice_tts_async("Unique both down test.")
            assert wav is None
            assert engine == "error"
            assert "TTS model" in tts.TTS_ERROR_MESSAGE
            assert "chat mode" in tts.TTS_ERROR_MESSAGE.lower()

    # 4. Prerecorded Cartesia fillers exist for EN and HI
    en_filler = tts.get_filler_wav("en")
    hi_filler = tts.get_filler_wav("hi")
    assert en_filler and en_filler.startswith(b"RIFF")
    assert hi_filler and hi_filler.startswith(b"RIFF")

    # 5. Prerecorded welcome clip loads without invoking live TTS
    with patch.object(tts, "synthesize_cartesia_wav") as mock_c:
        with patch.object(tts, "synthesize_sarvam_wav") as mock_s:
            clip = tts.get_welcome_clip()
            assert clip is not None
            text, wav = clip
            assert len(text) > 10 and wav.startswith(b"RIFF")
            mock_c.assert_not_called()
            mock_s.assert_not_called()


def test_stt_sarvam_falls_back_to_cartesia_before_local(monkeypatch):
    pcm = _make_loud_pcm()
    monkeypatch.setenv("STT_PROVIDER", "sarvam")
    monkeypatch.setenv("SARVAM_API_KEY", "test-sarvam-key")
    monkeypatch.setenv("CARTESIA_API_KEY", "test-cartesia-key")
    with patch.object(stt, "_transcribe_sarvam", side_effect=RuntimeError("sarvam down")):
        with patch.object(stt, "_transcribe_cartesia_pcm", return_value=("cartesia fallback ok", [])) as mock_c_stt:
            assert stt.transcribe_pcm16(pcm, 16000) == "cartesia fallback ok"
            mock_c_stt.assert_called_once()


def test_hindi_constraints_and_language_prompts():
    from backend.app.genie.constraints import extract_constraints
    from backend.app.genie.prompts import build_system_prompt

    c = extract_constraints("भाई, मुझे एक मसाला डोसा चाहिए बिना मूंगफली के और दूध से एलर्जी है")
    assert "peanut" in c.allergens
    assert "dairy" in c.allergens

    c2 = extract_constraints("भाई, please add paneer dosa बिना peanuts के।")
    assert "peanut" in c2.allergens

    p_hi = build_system_prompt(city="Pune", effective_diet="veg", effective_allergens=[], budget=500, cart_summary=None, reply_lang="hi")
    assert "Devanagari" in p_hi and "Do NOT reply in English" in p_hi

    p_en = build_system_prompt(city="Pune", effective_diet="veg", effective_allergens=[], budget=500, cart_summary=None, reply_lang="en")
    assert "English only" in p_en and "default language" in p_en

    p_default = build_system_prompt(city="Pune", effective_diet="veg", effective_allergens=[], budget=500, cart_summary=None, reply_lang=None)
    assert "English only" in p_default and "default language" in p_default

    p_hg = build_system_prompt(city="Pune", effective_diet="veg", effective_allergens=[], budget=500, cart_summary=None, reply_lang="hinglish")
    assert "Hinglish" in p_hg and "do NOT switch to pure English" in p_hg
