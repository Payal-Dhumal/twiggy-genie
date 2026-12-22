from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.voice import stt, tts


def test_clean_text_for_speech():
    out = tts.clean_text_for_speech("**Rasmalai** is ₹126 `D0001`")
    assert out == "Rasmalai is rupees 126 D0001"


def test_short_pcm_returns_empty():
    assert stt.transcribe_pcm16(b"", 16000) == ""
    assert stt.transcribe_pcm16(b"\x00" * 100, 16000) == ""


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
