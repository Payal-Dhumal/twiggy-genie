"""Full-duplex WebSocket voice endpoint reusing Genie agent & all 8 MCP tools."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend.app.auth.dependencies import SESSION_COOKIE_NAME
from backend.app.auth.service import issue_token, resolve_user_by_token
from backend.app.config import get_settings
from backend.app.db import SessionLocal
from backend.app.genie.agent import run_genie_turn
from backend.app.genie.mcp_client import MCPToolClient
from backend.app.voice import stt, tts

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


@router.get("/status")
def voice_status():
    return {
        "stt_engine": "faster-whisper" if stt.stt_available() else "unavailable",
        "stt_model": stt._model_name,
        "tts_engine": "piper" if tts.piper_available() else "browser",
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
        # Mint a short-lived MCP bearer token for this call session
        mcp_token, _ = issue_token(db, user, label="voice-call", is_session=True, ttl_hours=2)

    await websocket.accept()

    settings = get_settings()
    mcp_url = f"{settings.public_base_url}/mcp"
    transport = httpx.ASGITransport(app=websocket.app)
    mcp_client = MCPToolClient(mcp_url=mcp_url, bearer_token=mcp_token, transport=transport)

    conversation_id: str | None = websocket.query_params.get("conversation_id") or None
    audio_buffer = bytearray()
    muted = False
    active_task: asyncio.Task | None = None
    send_lock = asyncio.Lock()

    async def send_json(payload: dict[str, Any]) -> None:
        async with send_lock:
            await websocket.send_text(json.dumps(payload, ensure_ascii=False))

    async def send_bytes(data: bytes) -> None:
        async with send_lock:
            await websocket.send_bytes(data)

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
            await send_json({"type": "transcript", "role": "user", "text": text})
            await send_json({"type": "status", "state": "thinking"})

            assistant_parts: list[str] = []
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
                    await send_json({"type": "genie_event", "event": ev_name, "data": ev_data})

            reply_text = "".join(assistant_parts).strip()
            if not reply_text:
                await send_json({"type": "status", "state": "listening"})
                return

            await send_json({"type": "status", "state": "speaking"})
            spoken_wav = None
            if tts.piper_available():
                spoken_wav = await asyncio.to_thread(tts.synthesize_wav, reply_text)

            if spoken_wav:
                await send_json({"type": "tts_start", "engine": "piper", "text": reply_text})
                await send_bytes(spoken_wav)
                await send_json({"type": "tts_end"})
            else:
                await send_json({"type": "tts_start", "engine": "browser", "text": reply_text})
                await send_json({"type": "tts_end"})

            await send_json({"type": "status", "state": "listening"})
        except asyncio.CancelledError:
            await send_json({"type": "status", "state": "interrupted"})
            raise
        except Exception as exc:
            await send_json({"type": "error", "message": f"Voice turn failed: {exc}"})
            await send_json({"type": "status", "state": "listening"})

    tts_engine = "piper" if tts.piper_available() else "browser"
    await send_json(
        {
            "type": "ready",
            "conversation_id": conversation_id,
            "stt": "faster-whisper" if stt.stt_available() else "unavailable",
            "tts": tts_engine,
        }
    )
    await send_json({"type": "status", "state": "listening"})

    try:
        while True:
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                break

            if "bytes" in msg and msg["bytes"] is not None:
                if not muted:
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
            elif mtype == "mute":
                muted = bool(data.get("muted", False))
                if muted:
                    audio_buffer.clear()
                await send_json({"type": "status", "state": "muted" if muted else "listening"})
            elif mtype == "interrupt":
                await cancel_active()
                audio_buffer.clear()
                await send_json({"type": "status", "state": "listening"})
            elif mtype == "end":
                await cancel_active()
                break
            elif mtype == "text_utterance":
                text = str(data.get("text") or "").strip()
                if text:
                    await cancel_active()
                    audio_buffer.clear()
                    active_task = asyncio.create_task(process_turn(text))
            elif mtype == "utterance_end":
                pcm = bytes(audio_buffer)
                audio_buffer.clear()
                if not pcm:
                    continue
                if not stt.stt_available():
                    await send_json({"type": "error", "message": "Faster-Whisper is not installed on the server."})
                    continue
                await cancel_active()
                await send_json({"type": "status", "state": "transcribing"})
                try:
                    transcript = await asyncio.to_thread(stt.transcribe_pcm16, pcm, 16000)
                except Exception as exc:
                    await send_json({"type": "error", "message": f"Speech recognition failed: {exc}"})
                    await send_json({"type": "status", "state": "listening"})
                    continue
                if transcript:
                    active_task = asyncio.create_task(process_turn(transcript))
                else:
                    await send_json({"type": "status", "state": "listening"})
    except WebSocketDisconnect:
        pass
    finally:
        await cancel_active()
