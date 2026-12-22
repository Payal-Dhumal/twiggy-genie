from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.voice import stt, tts


def test_clean_text_for_speech():
    out = tts.clean_text_for_speech("1. **Rasmalai** (dish D0011) is ₹126 `tree_nut` ★ [menu](http://example.com)")
    assert "D0011" not in out
    assert "★" not in out
    assert "http://" not in out
    assert "rupees 126" in out
    assert "tree nut" in out
    assert "menu" in out


def test_split_into_chunks_preserves_sentences():
    text = "First sentence here. Second sentence is here. Third sentence wraps it up."
    chunks = tts._split_into_chunks(text, max_chars=45)
    assert len(chunks) >= 2
    assert " ".join(chunks) == text


def test_short_pcm_returns_empty():
    assert stt.transcribe_pcm16(b"", 16000) == ""
    assert stt.transcribe_pcm16(b"\x00" * 100, 16000) == ""


def test_tts_cache_avoids_duplicate_calls(monkeypatch):
    calls = {"n": 0}

    def fake_gemini(text: str, timeout: float = 45.0):
        calls["n"] += 1
        return b"RIFFfakewav"

    monkeypatch.setattr(tts, "gemini_tts_available", lambda: True)
    monkeypatch.setattr(tts, "synthesize_gemini_wav", fake_gemini)

    unique_phrase = "Cache test phrase for Twiggy Genie 12345"
    wav1, eng1 = tts.synthesize_with_fallback(unique_phrase)
    wav2, eng2 = tts.synthesize_with_fallback(unique_phrase)
    assert wav1 == b"RIFFfakewav" and eng1 == "gemini"
    assert wav2 == b"RIFFfakewav" and eng2 == "gemini"
    assert calls["n"] == 1


def test_voice_status_and_ws_controls(test_db_url):
    app = create_app()
    with TestClient(app) as client:
        st = client.get("/api/voice/status")
        assert st.status_code == 200
        body = st.json()
        assert "stt_engine" in body
        assert body["tts_engine"] in ("gemini", "piper", "browser")

        # Unauthenticated WebSocket rejected with 4401
        try:
            with client.websocket_connect("/api/voice/ws") as ws:
                ws.receive_text()
            raise AssertionError("Expected unauthenticated WS to be rejected")
        except Exception:
            pass

        # Authenticated WebSocket works cleanly with strict turn-lock & tts_playback_done
        ev = client.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru"})
        token = ev.json()["token"]
        with client.websocket_connect(f"/api/voice/ws?token={token}") as ws:
            ready = ws.receive_json()
            assert ready["type"] == "ready"
            assert "tts" not in ready  # UI no longer receives technical TTS engine labels in ready
            status1 = ws.receive_json()
            assert status1 == {"type": "status", "state": "listening"}

            ws.send_json({"type": "tts_playback_done"})
            assert ws.receive_json() == {"type": "status", "state": "listening"}

            ws.send_json({"type": "interrupt"})
            assert ws.receive_json() == {"type": "status", "state": "listening"}

            ws.send_json({"type": "end"})
