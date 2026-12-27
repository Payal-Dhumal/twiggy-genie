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
    """Synthesize (or serve from cache) WAV audio using Cartesia primary -> Sarvam fallback."""
    spoken_wav, engine, cache_hit, det = await tts.synthesize_voice_tts_async(payload.text)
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
    from fastapi import HTTPException

    raise HTTPException(status_code=503, detail=tts.TTS_ERROR_MESSAGE)


@router.get("/status")
def voice_status():
    stt_prov = stt.get_stt_provider()
    if stt_prov == "sarvam" and stt.stt_available():
        stt_engine = "sarvam"
        stt_model = stt.get_sarvam_stt_model()
        stt_mode = stt.get_sarvam_stt_mode()
    elif stt_prov == "cartesia" and stt.cartesia_stt_available():
        stt_engine = "cartesia"
        stt_model = stt.get_cartesia_stt_model()
        stt_mode = None
    else:
        stt_engine = "faster-whisper" if stt.stt_available() else "unavailable"
        stt_model = stt._model_name
        stt_mode = None

    local_fb = f"faster-whisper ({stt._model_name})" if stt._local_whisper_installed() else "none"
    if stt_prov == "sarvam" and stt.cartesia_stt_available():
        stt_fallback = f"cartesia -> {local_fb}" if local_fb != "none" else "cartesia"
    else:
        stt_fallback = local_fb

    tts_engine = tts.preferred_tts_engine()
    tts_sarvam = tts.sarvam_tts_available()
    tts_cartesia = tts.cartesia_tts_available()
    if tts_engine == "cartesia":
        tts_model = tts.get_cartesia_tts_model()
        tts_speaker = tts.get_cartesia_voice_id()
        tts_fallback = "sarvam" if tts_sarvam else "none"
    elif tts_engine == "sarvam":
        tts_model = tts.get_sarvam_tts_model()
        tts_speaker = tts.get_sarvam_tts_speaker()
        tts_fallback = "cartesia" if tts_cartesia else "none"
    else:
        tts_model = None
        tts_speaker = None
        tts_fallback = "browser"
    return {
        "stt_provider": stt_prov,
        "stt_engine": stt_engine,
        "stt_model": stt_model,
        "stt_mode": stt_mode,
        "stt_fallback": stt_fallback,
        "tts_engine": tts_engine,
        "tts_model": tts_model,
        "tts_speaker": tts_speaker,
        "tts_fallback": tts_fallback,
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

    async def process_turn(text: str, stt_languages: list[dict[str, Any]] | None = None) -> None:
        nonlocal conversation_id
        audio_dispatch_lock = asyncio.Lock()
        main_tts_dispatched = False
        filler_task: asyncio.Task | None = None

        try:
            det = lang_detect.detect_language(text, stt_languages=stt_languages)
            logger.info(
                "Voice LLM turn start (lang=%s, conf=%.2f, stt_langs=%s): %r",
                det.lang,
                det.confidence,
                stt_languages or [],
                text,
            )
            await send_json({"type": "transcript", "role": "user", "text": text, "lang": det.lang})
            await send_json({"type": "status", "state": "thinking"})

            async def _maybe_send_filler() -> None:
                import os

                try:
                    delay_s = float(os.getenv("VOICE_FILLER_DELAY_S", "2.0"))
                except ValueError:
                    delay_s = 2.0
                await asyncio.sleep(max(0.2, delay_s))
                filler_wav = tts.get_filler_wav(det.lang)
                if not filler_wav:
                    return
                async with audio_dispatch_lock:
                    if main_tts_dispatched:
                        return
                    logger.info("Sending prerecorded Cartesia filler (lang=%s, bytes=%d)", det.lang, len(filler_wav))
                    await send_json({"type": "filler_start"})
                    await send_bytes(filler_wav)
                    await send_json({"type": "filler_end"})

            filler_task = asyncio.create_task(_maybe_send_filler())

            assistant_parts: list[str] = []
            buffered_events: list[tuple[str, dict[str, Any]]] = []
            should_end_call = False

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
                    reply_lang_override=det.lang,
                ):
                    parsed = _parse_sse_chunk(chunk)
                    if not parsed:
                        continue
                    ev_name, ev_data = parsed
                    if ev_name == "done":
                        if isinstance(ev_data.get("conversation_id"), str):
                            conversation_id = ev_data["conversation_id"]
                        if ev_data.get("end_call"):
                            should_end_call = True
                    if ev_name == "token":
                        assistant_parts.append(ev_data.get("text", ""))
                        buffered_events.append((ev_name, ev_data))
                    elif ev_name in ("cards", "cart", "preview", "payment_ui", "order_status", "tool_start", "tool_result"):
                        # Emit state-mutation, payment UI, cards & tool events immediately so UI never waits on TTS
                        await send_json({"type": "genie_event", "event": ev_name, "data": ev_data})
                    else:
                        buffered_events.append((ev_name, ev_data))

            reply_text = "".join(assistant_parts).strip()
            if not reply_text:
                async with audio_dispatch_lock:
                    main_tts_dispatched = True
                if filler_task and not filler_task.done():
                    filler_task.cancel()
                for ev_name, ev_data in buffered_events:
                    await send_json({"type": "genie_event", "event": ev_name, "data": ev_data})
                await unlock_and_listen()
                return

            # Keep status in `thinking` while preparing strict cloud TTS audio.
            # Always match TTS language to the ACTUAL reply language.
            reply_det = lang_detect.detect_language(reply_text)
            if reply_det.lang in ("hi", "hi-latn", "hinglish"):
                force_tts_lang = "hi-IN"
            else:
                force_tts_lang = "en-IN"
            spoken_wav, active_tts, cache_hit, tts_det = await tts.synthesize_voice_tts_async(
                reply_text,
                force_lang=force_tts_lang,
            )
            effective_locale = force_tts_lang
            logger.info(
                "Voice TTS ready: engine=%s lang=%s locale=%s cache=%s bytes=%d end_call=%s",
                active_tts,
                tts_det.lang,
                effective_locale,
                "HIT" if cache_hit else "MISS",
                len(spoken_wav) if spoken_wav else 0,
                should_end_call,
            )

            async with audio_dispatch_lock:
                main_tts_dispatched = True
                if filler_task and not filler_task.done():
                    filler_task.cancel()

                # Emit buffered token/done events FIRST so client has text ready when audio plays
                for ev_name, ev_data in buffered_events:
                    await send_json({"type": "genie_event", "event": ev_name, "data": ev_data})

                if active_tts == "error" or not spoken_wav:
                    await send_json(
                        {
                            "type": "tts_error",
                            "message": tts.TTS_ERROR_MESSAGE,
                            "end_call": should_end_call,
                        }
                    )
                    await unlock_and_listen()
                    return

                await send_json(
                    {
                        "type": "tts_start",
                        "engine": active_tts,
                        "lang": "hi" if force_tts_lang == "hi-IN" else "en",
                        "locale": effective_locale,
                        "text": reply_text,
                        "end_call": should_end_call,
                    }
                )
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
        finally:
            if filler_task and not filler_task.done():
                filler_task.cancel()
                try:
                    await filler_task
                except (asyncio.CancelledError, Exception):
                    pass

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
        # Always serve a prerecorded welcome clip — never call live TTS for welcome messages.
        welcome_clip = tts.get_welcome_clip()
        if welcome_clip is not None:
            greeting, greet_wav = welcome_clip
            turn_locked = True
            logger.info("Serving prerecorded welcome clip (bytes=%d)", len(greet_wav))
            await send_json({"type": "genie_event", "event": "token", "data": {"text": greeting}})
            await send_json({"type": "genie_event", "event": "done", "data": {"conversation_id": conversation_id}})
            await send_json(
                {
                    "type": "tts_start",
                    "engine": "prerecorded",
                    "lang": "en",
                    "locale": "en-IN",
                    "text": greeting,
                }
            )
            await send_bytes(greet_wav)
            await send_json({"type": "tts_end"})
            await send_json({"type": "status", "state": "speaking"})
        else:
            logger.warning("No prerecorded welcome clip found in backend/app/voice/welcome/")
            await send_json({"type": "status", "state": "listening"})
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
            elif mtype == "card_saved":
                card_info = data.get("card") or {}
                nickname = str(card_info.get("nickname") or "your card").strip()
                last4 = str(card_info.get("last4") or "").strip()
                amount = 0
                reply_lang = "en"
                if conversation_id:
                    from backend.app.genie.models import GenieConversation, GenieMessage

                    with SessionLocal() as db:
                        conv = db.get(GenieConversation, conversation_id)
                        if conv is not None and conv.user_id == user_id:
                            conv.payment_method = "card"
                            conv.payment_summary = f"{nickname} (•••• {last4})" if last4 else nickname
                            conv.payment_stage = "awaiting_card_confirm"
                            amount = int(conv.pending_total or 0)
                            # Match the language of the last user turn in this conversation
                            last_user = next((m for m in reversed(conv.messages) if m.role == "user"), None)
                            if last_user:
                                reply_lang = lang_detect.detect_language(last_user.content).lang
                            db.commit()

                if reply_lang == "hi":
                    card_desc = f"'{nickname}'" + (f" (आखिरी अंक {last4})" if last4 else "")
                    amt_part = f" ₹{amount} के" if amount > 0 else ""
                    confirm_msg = (
                        f"कार्ड {card_desc} जोड़ने के लिए धन्यवाद। "
                        f"क्या आप अपना{amt_part} ऑर्डर कन्फर्म करने के लिए इस कार्ड का इस्तेमाल करना चाहते हैं?"
                    )
                    tts_locale = "hi-IN"
                elif reply_lang in ("hi-latn", "hinglish"):
                    card_desc = f"'{nickname}'" + (f" (ending in {last4})" if last4 else "")
                    amt_part = f" ₹{amount} ka" if amount > 0 else ""
                    confirm_msg = (
                        f"Card {card_desc} add karne ke liye thanks! "
                        f"Kya aap apna{amt_part} order confirm karne ke liye yahi card use karna chahenge?"
                    )
                    tts_locale = "hi-IN"
                else:
                    card_desc = f"'{nickname}'" + (f" ending in {last4}" if last4 else "")
                    amt_part = f" for ₹{amount}" if amount > 0 else ""
                    confirm_msg = (
                        f"Thanks for adding your card {card_desc}. "
                        f"Would you like to use this card to confirm your order{amt_part}?"
                    )
                    tts_locale = "en-IN"

                if conversation_id:
                    from backend.app.clock import now_utc
                    from backend.app.genie.models import GenieMessage

                    with SessionLocal() as db:
                        db.add(
                            GenieMessage(
                                conversation_id=conversation_id,
                                role="assistant",
                                content=confirm_msg,
                                tool_trace_json=[],
                                meta_json={"conversation_id": conversation_id, "card_saved_prompt": True},
                                created_at=now_utc(),
                            )
                        )
                        db.commit()

                turn_locked = True
                audio_buffer.clear()
                await send_json({"type": "status", "state": "thinking"})
                wav, eng, _hit, _det = await tts.synthesize_voice_tts_async(
                    confirm_msg,
                    force_lang=tts_locale,
                )
                await send_json({"type": "genie_event", "event": "token", "data": {"text": confirm_msg}})
                await send_json({"type": "genie_event", "event": "done", "data": {"conversation_id": conversation_id}})
                if eng == "error" or not wav:
                    await send_json({"type": "tts_error", "message": tts.TTS_ERROR_MESSAGE})
                    await unlock_and_listen()
                else:
                    await send_json(
                        {
                            "type": "tts_start",
                            "engine": eng,
                            "lang": "hi" if tts_locale == "hi-IN" else "en",
                            "locale": tts_locale,
                            "text": confirm_msg,
                        }
                    )
                    await send_bytes(wav)
                    await send_json({"type": "tts_end"})
                    await send_json({"type": "status", "state": "speaking"})
            elif mtype == "order_paid":
                order_info = data.get("order") or {}
                pay_label = str(data.get("payment_label") or "UPI").strip()
                rest_name = str(order_info.get("restaurant_name") or "the restaurant").strip()
                total = int(order_info.get("total") or 0)
                eta = int(order_info.get("eta_minutes") or 30)
                short_ref = str(order_info.get("order_id") or "")[:8]
                items_raw = order_info.get("items") or []
                item_parts = [
                    f"{it.get('quantity', 1)} {it.get('name', '').strip()}"
                    for it in items_raw
                    if isinstance(it, dict) and str(it.get("name") or "").strip()
                ]
                reply_lang = "en"
                if conversation_id:
                    from backend.app.genie.models import GenieConversation

                    with SessionLocal() as db:
                        conv = db.get(GenieConversation, conversation_id)
                        if conv is not None and conv.user_id == user_id:
                            last_user = next((m for m in reversed(conv.messages) if m.role == "user"), None)
                            if last_user:
                                reply_lang = lang_detect.detect_language(last_user.content).lang
                            # Record placed order into user's JSON memory too
                            from backend.app.genie.memory import record_placed_order

                            pay_key = "upi" if "upi" in pay_label.lower() else ("card" if "card" in pay_label.lower() else "cod")
                            record_placed_order(
                                db,
                                user_id,
                                order_info,
                                payment_method=pay_key,
                                payment_summary=pay_label,
                            )

                if not item_parts:
                    items_summary = "your meal" if reply_lang == "en" else "आपका खाना"
                elif len(item_parts) == 1:
                    items_summary = item_parts[0]
                elif len(item_parts) == 2:
                    join = " और " if reply_lang == "hi" else " and "
                    items_summary = f"{item_parts[0]}{join}{item_parts[1]}"
                else:
                    join = ", और " if reply_lang == "hi" else ", and "
                    items_summary = ", ".join(item_parts[:-1]) + join + item_parts[-1]

                if reply_lang == "hi":
                    pay_hi = "यूपीआई" if "upi" in pay_label.lower() else ("कैश ऑन डिलीवरी" if "cash" in pay_label.lower() or "cod" in pay_label.lower() else pay_label)
                    ack_msg = (
                        f"{pay_hi} से पेमेंट मिल गया है! आपका ऑर्डर लग गया है! "
                        f"{rest_name} से {items_summary} ₹{total} में कन्फर्म हो गया है। "
                        f"आपका खाना लगभग {eta} मिनट में पहुँच जाएगा। ऑर्डर रेफरेंस {short_ref} है।"
                    )
                    tts_locale = "hi-IN"
                elif reply_lang in ("hi-latn", "hinglish"):
                    ack_msg = (
                        f"{pay_label} se payment mil gaya! Order placed! "
                        f"{rest_name} se aapka {items_summary} ₹{total} mein confirm ho gaya hai. "
                        f"Lagbhag {eta} minute mein deliver ho jayega. Order reference {short_ref} hai."
                    )
                    tts_locale = "hi-IN"
                else:
                    ack_msg = (
                        f"Payment received via {pay_label}! Order placed! "
                        f"Your order of {items_summary} from {rest_name} is confirmed for ₹{total}. "
                        f"It should arrive in about {eta} minutes. Your order reference is {short_ref}."
                    )
                    tts_locale = "en-IN"

                if conversation_id:
                    from backend.app.clock import now_utc
                    from backend.app.genie.models import GenieMessage

                    with SessionLocal() as db:
                        db.add(
                            GenieMessage(
                                conversation_id=conversation_id,
                                role="assistant",
                                content=ack_msg,
                                tool_trace_json=[],
                                meta_json={"conversation_id": conversation_id, "order_paid_ack": True},
                                created_at=now_utc(),
                            )
                        )
                        db.commit()

                turn_locked = True
                audio_buffer.clear()
                await send_json({"type": "status", "state": "thinking"})
                wav, eng, _hit, _det = await tts.synthesize_voice_tts_async(
                    ack_msg,
                    force_lang=tts_locale,
                )
                await send_json({"type": "genie_event", "event": "token", "data": {"text": ack_msg}})
                await send_json({"type": "genie_event", "event": "done", "data": {"conversation_id": conversation_id}})
                if eng == "error" or not wav:
                    await send_json({"type": "tts_error", "message": tts.TTS_ERROR_MESSAGE})
                    await unlock_and_listen()
                else:
                    await send_json(
                        {
                            "type": "tts_start",
                            "engine": eng,
                            "lang": "hi" if tts_locale == "hi-IN" else "en",
                            "locale": tts_locale,
                            "text": ack_msg,
                        }
                    )
                    await send_bytes(wav)
                    await send_json({"type": "tts_end"})
                    await send_json({"type": "status", "state": "speaking"})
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
                    transcript, stt_languages = await asyncio.to_thread(stt.transcribe_pcm16_with_meta, pcm, 16000)
                except Exception as exc:
                    await send_json({"type": "error", "message": f"Speech recognition failed: {exc}"})
                    await unlock_and_listen()
                    continue
                if transcript:
                    await send_json({"type": "stt_result", "text": transcript, "empty": False})
                    active_task = asyncio.create_task(process_turn(transcript, stt_languages))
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
