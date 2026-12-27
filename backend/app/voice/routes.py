"""Full-duplex WebSocket voice endpoint reusing Genie agent & all 8 MCP tools.

Strict single-turn lock:
- Once a user utterance starts processing, no new audio bytes, utterance_end, or
  text_utterance are accepted until TTS playback finishes (client sends
  `tts_playback_done`) or an error/empty transcript occurs.
- Genie text and card events are buffered until TTS audio is synthesized so text
  and audio start at the exact same moment.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from backend.app.auth.dependencies import SESSION_COOKIE_NAME, get_current_user
from backend.app.auth.service import issue_token, resolve_user_by_token, revoke_raw_token
from backend.app.config import get_settings
from backend.app.db import SessionLocal
from backend.app.genie.agent import run_genie_turn
from backend.app.genie.mcp_client import MCPToolClient
from backend.app.voice import lang_detect, stt, tts

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/voice", tags=["voice"])


def _extract_ws_token(websocket: WebSocket) -> str | None:
    query_tok = websocket.query_params.get("token")
    if query_tok and query_tok.strip():
        return query_tok.strip()
    auth_header = websocket.headers.get("authorization") or websocket.headers.get("Authorization")
    if auth_header:
        parts = auth_header.strip().split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            return parts[1].strip()
    cookie_tok = websocket.cookies.get(SESSION_COOKIE_NAME)
    if cookie_tok and cookie_tok.strip():
        return cookie_tok.strip()
    return None


def _parse_sse_chunk(chunk: str) -> tuple[str, dict[str, Any]] | None:
    event_name = ""
    data_lines: list[str] = []
    for line in chunk.strip().splitlines():
        if line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())
    if not event_name or not data_lines:
        return None
    try:
        return event_name, json.loads("\n".join(data_lines))
    except json.JSONDecodeError:
        return None


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@router.post("/speak")
async def speak_text(payload: SpeakRequest, _user=Depends(get_current_user)):
    """Synthesize (or serve from cache) WAV audio using language-aware TTS routing."""
    spoken_wav, engine, cache_hit, det = await tts.synthesize_routed_async(payload.text)
    if spoken_wav:
        return Response(
            content=spoken_wav,
            media_type="audio/wav",
            headers={
                "X-TTS-Engine": engine,
                "X-TTS-Cache": "HIT" if cache_hit else "MISS",
                "X-TTS-Lang": det.lang,
                "X-TTS-Locale": det.tts_locale,
                "Cache-Control": "private, max-age=3600",
            },
        )
    return Response(
        status_code=204,
        headers={
            "X-TTS-Engine": "browser",
            "X-TTS-Lang": det.lang,
            "X-TTS-Locale": det.tts_locale,
        },
    )


@router.get("/status")
def voice_status():
    stt_prov = stt.get_stt_provider()
    return {
        "stt_provider": stt_prov,
        "stt_engine": "sarvam" if stt_prov == "sarvam" and stt.stt_available() else ("faster-whisper" if stt.stt_available() else "unavailable"),
        "stt_model": stt.get_sarvam_stt_model() if stt_prov == "sarvam" else stt._model_name,
        "stt_mode": stt.get_sarvam_stt_mode() if stt_prov == "sarvam" else None,
        "stt_fallback": f"faster-whisper ({stt._model_name})" if stt._local_whisper_installed() else "none",
        "tts_engine": tts.preferred_tts_engine(),
        "tts_model": tts.get_sarvam_tts_model() if tts.sarvam_tts_available() else (tts.get_cartesia_tts_model() if tts.cartesia_tts_available() else None),
        "tts_speaker": tts.get_sarvam_tts_speaker() if tts.sarvam_tts_available() else None,
        "tts_fallback": "cartesia -> browser" if tts.cartesia_tts_available() else "browser",
        "lang_detector": "heuristic-hinglish-v1",
        "piper_voice_path": str(tts.get_piper_voice_path()),
        "piper_model_present": tts.get_piper_voice_path().exists(),
    }


@router.websocket("/ws")
async def voice_ws(websocket: WebSocket):
    raw_token = _extract_ws_token(websocket)
    with SessionLocal() as db:
        user = resolve_user_by_token(db, raw_token) if raw_token else None
        if user is None:
            await websocket.close(code=4401, reason="Unauthorized")
            return
        user_id = user.id
        profile = user.profile
        profile_city = profile.city if profile else "Bengaluru"
        profile_diet = profile.diet if profile else "nonveg"
        profile_allergens = list(profile.allergens_json or []) if profile else []
        profile_budget = profile.default_budget if profile else None
        mcp_token, _ = issue_token(db, user, label="voice-call", is_session=True, ttl_hours=2)

    await websocket.accept()

    settings = get_settings()
    mcp_url = f"{settings.public_base_url}/mcp"
    transport = httpx.ASGITransport(app=websocket.app)
    mcp_client = MCPToolClient(mcp_url=mcp_url, bearer_token=mcp_token, transport=transport)

    conversation_id: str | None = websocket.query_params.get("conversation_id") or None
    audio_buffer = bytearray()
    turn_locked = False
    active_task: asyncio.Task | None = None
    send_lock = asyncio.Lock()

    async def send_json(payload: dict[str, Any]) -> None:
        async with send_lock:
            await websocket.send_text(json.dumps(payload, ensure_ascii=False))

    async def send_bytes(data: bytes) -> None:
        async with send_lock:
            await websocket.send_bytes(data)

    async def unlock_and_listen() -> None:
        nonlocal turn_locked
        turn_locked = False
        audio_buffer.clear()
        await send_json({"type": "status", "state": "listening"})

    async def cancel_active() -> None:
        nonlocal active_task
        if active_task and not active_task.done():
            active_task.cancel()
            try:
                await active_task
            except (asyncio.CancelledError, Exception):
                pass
        active_task = None

    async def process_turn(text: str) -> None:
        nonlocal conversation_id
        try:
            det = lang_detect.detect_language(text)
            logger.info("Voice LLM turn start (lang=%s, conf=%.2f): %r", det.lang, det.confidence, text)
            await send_json({"type": "transcript", "role": "user", "text": text, "lang": det.lang})
            await send_json({"type": "status", "state": "thinking"})

            assistant_parts: list[str] = []
            buffered_events: list[tuple[str, dict[str, Any]]] = []

            with SessionLocal() as db:
                async for chunk in run_genie_turn(
                    db=db,
                    user_id=user_id,
                    message=text,
                    conversation_id=conversation_id,
                    mcp_client=mcp_client,
                    profile_city=profile_city,
                    profile_diet=profile_diet,
                    profile_allergens=profile_allergens,
                    profile_budget=profile_budget,
                ):
                    parsed = _parse_sse_chunk(chunk)
                    if not parsed:
                        continue
                    ev_name, ev_data = parsed
                    if ev_name == "done" and isinstance(ev_data.get("conversation_id"), str):
                        conversation_id = ev_data["conversation_id"]
                    if ev_name == "token":
                        assistant_parts.append(ev_data.get("text", ""))
                        buffered_events.append((ev_name, ev_data))
                    elif ev_name in ("cards", "cart", "preview", "order_status", "tool_start", "tool_result"):
                        # Emit state-mutation, cards & tool events immediately so UI never waits on TTS
                        await send_json({"type": "genie_event", "event": ev_name, "data": ev_data})
                    else:
                        buffered_events.append((ev_name, ev_data))

            reply_text = "".join(assistant_parts).strip()
            if not reply_text:
                for ev_name, ev_data in buffered_events:
                    await send_json({"type": "genie_event", "event": ev_name, "data": ev_data})
                await unlock_and_listen()
                return

            # Keep status in `thinking` while preparing language-routed TTS audio.
            # When the user spoke English, force `en-IN` so prices, totals & times are always spoken in English.
            force_tts_lang = "en-IN" if det.lang == "en" else None
            spoken_wav, active_tts, cache_hit, tts_det = await tts.synthesize_routed_async(
                reply_text,
                force_lang=force_tts_lang,
            )
            effective_locale = force_tts_lang or tts_det.tts_locale
            logger.info(
                "Voice TTS ready: engine=%s lang=%s locale=%s cache=%s bytes=%d",
                active_tts,
                tts_det.lang,
                effective_locale,
                "HIT" if cache_hit else "MISS",
                len(spoken_wav) if spoken_wav else 0,
            )

            # Emit buffered token/done events FIRST so client has text ready before tts_start triggers flush+playback
            for ev_name, ev_data in buffered_events:
                await send_json({"type": "genie_event", "event": ev_name, "data": ev_data})

            await send_json(
                {
                    "type": "tts_start",
                    "engine": active_tts,
                    "lang": "en" if force_tts_lang == "en-IN" else tts_det.lang,
                    "locale": effective_locale,
                    "text": reply_text,
                }
            )
            if spoken_wav:
                await send_bytes(spoken_wav)
            await send_json({"type": "tts_end"})
            await send_json({"type": "status", "state": "speaking"})
            # Wait for client `tts_playback_done` before unlocking turn and reactivating mic.
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Voice turn failed")
            await send_json({"type": "error", "message": f"Voice turn failed: {exc}"})
            await unlock_and_listen()

    await send_json(
        {
            "type": "ready",
            "conversation_id": conversation_id,
        }
    )

    # ONLY greet on a brand-new conversation (never on reconnect or existing conversation_id)
    has_existing_history = False
    if conversation_id:
        from sqlalchemy import select
        from backend.app.genie.models import GenieMessage

        with SessionLocal() as db:
            has_existing_history = (
                db.execute(
                    select(GenieMessage.id)
                    .where(GenieMessage.conversation_id == conversation_id)
                    .limit(1)
                ).first()
                is not None
            )

    if not conversation_id and not has_existing_history:
        greeting = "Hi! I'm Genie. What would you like to eat today?"
        turn_locked = True
        greet_wav, greet_engine, _cache_hit, greet_det = await tts.synthesize_routed_async(
            greeting,
            force_lang="en-IN",
        )
        await send_json({"type": "genie_event", "event": "token", "data": {"text": greeting}})
        await send_json({"type": "genie_event", "event": "done", "data": {"conversation_id": conversation_id}})
        await send_json(
            {
                "type": "tts_start",
                "engine": greet_engine,
                "lang": greet_det.lang,
                "locale": greet_det.tts_locale,
                "text": greeting,
            }
        )
        if greet_wav:
            await send_bytes(greet_wav)
        await send_json({"type": "tts_end"})
        await send_json({"type": "status", "state": "speaking"})
    else:
        await send_json({"type": "status", "state": "listening"})

    try:
        while True:
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                break

            if "bytes" in msg and msg["bytes"] is not None:
                if not turn_locked:
                    audio_buffer.extend(msg["bytes"])
                    # Guard memory on 8 GB RAM: cap single utterance buffer at ~60s of 16kHz PCM16 (~1.9 MB)
                    if len(audio_buffer) > 1_920_000:
                        del audio_buffer[:-1_920_000]
                continue

            raw_text = msg.get("text")
            if not raw_text:
                continue
            try:
                data = json.loads(raw_text)
            except json.JSONDecodeError:
                continue

            mtype = data.get("type")
            if mtype == "start":
                if isinstance(data.get("conversation_id"), str) and data["conversation_id"]:
                    conversation_id = data["conversation_id"]
            elif mtype == "tts_playback_done":
                logger.info("Voice turn complete; unlocking mic")
                await unlock_and_listen()
            elif mtype == "interrupt":
                await cancel_active()
                await unlock_and_listen()
            elif mtype == "end":
                await cancel_active()
                break
            elif mtype == "text_utterance":
                if turn_locked:
                    continue
                text = str(data.get("text") or "").strip()
                if text:
                    turn_locked = True
                    audio_buffer.clear()
                    active_task = asyncio.create_task(process_turn(text))
            elif mtype == "utterance_end":
                if turn_locked:
                    audio_buffer.clear()
                    continue
                pcm = bytes(audio_buffer)
                audio_buffer.clear()
                if not pcm:
                    continue
                if not stt.stt_available():
                    await send_json({"type": "error", "message": "Speech recognition is unavailable on the server."})
                    continue
                turn_locked = True
                await send_json({"type": "status", "state": "thinking"})
                try:
                    transcript = await asyncio.to_thread(stt.transcribe_pcm16, pcm, 16000)
                except Exception as exc:
                    await send_json({"type": "error", "message": f"Speech recognition failed: {exc}"})
                    await unlock_and_listen()
                    continue
                if transcript:
                    await send_json({"type": "stt_result", "text": transcript, "empty": False})
                    active_task = asyncio.create_task(process_turn(transcript))
                else:
                    await send_json({"type": "stt_result", "text": "", "empty": True})
                    await unlock_and_listen()
    except WebSocketDisconnect:
        pass
    finally:
        await cancel_active()
        try:
            with SessionLocal() as db:
                revoke_raw_token(db, mcp_token)
        except Exception:
            pass
