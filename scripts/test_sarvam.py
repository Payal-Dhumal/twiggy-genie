"""Minimal verification script for Sarvam AI TTS (Bulbul v4 Flash) + STT (Saaras v4 codemix)."""

from __future__ import annotations

import base64
import os
from pathlib import Path

from sarvamai import SarvamAI

# Load .env without printing secrets
env_path = Path(__file__).resolve().parents[1] / ".env"
if env_path.exists():
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

api_key = os.environ.get("SARVAM_API_KEY", "").strip()
if not api_key:
    raise SystemExit("SARVAM_API_KEY not found in environment or .env")

client = SarvamAI(api_subscription_key=api_key)

# 1. Text-to-Speech: Bulbul v4 Flash (female Hinglish companion voice)
tts_model = os.environ.get("SARVAM_TTS_MODEL", "bulbul:v4-flash")
tts_speaker = os.environ.get("SARVAM_TTS_SPEAKER", "simran_enhi_companion")
sample_text = "Hi! I'm Genie. What would you like to eat today? Spicy paneer dosa ya kuch sweet?"

print(f"Calling Sarvam TTS model={tts_model} speaker={tts_speaker}...")
tts_resp = client.text_to_speech.convert(
    text=sample_text,
    language_code="hi-IN",
    model=tts_model,
    speaker=tts_speaker,
    output_audio_codec="wav",
    enable_preprocessing=True,
)
audios = getattr(tts_resp, "audios", None) or []
if not audios:
    raise SystemExit(f"TTS returned no audio: {tts_resp}")

out_path = Path(__file__).resolve().parent / "sarvam_test.wav"
out_path.write_bytes(base64.b64decode(audios[0]))
print(f"Saved TTS audio to {out_path} ({out_path.stat().st_size} bytes)")

# 2. Speech-to-Text: Saaras v4 codemix
stt_model = os.environ.get("SARVAM_STT_MODEL", "saaras:v4")
stt_mode = os.environ.get("SARVAM_STT_MODE", "codemix")
print(f"Calling Sarvam STT model={stt_model} mode={stt_mode}...")
with out_path.open("rb") as f:
    stt_resp = client.speech_to_text.transcribe(
        file=f,
        model=stt_model,
        language_code="unknown",
        mode=stt_mode,
        keyterms=["Genie", "dosa", "paneer", "biryani", "rasmalai", "moongfali", "peanut", "jain"],
    )
print(f"STT transcript: {getattr(stt_resp, 'transcript', stt_resp)!r}")
print(f"STT language:   {getattr(stt_resp, 'language_code', None)!r}")
