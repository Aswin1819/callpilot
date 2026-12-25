"""Voice server (port 8206): websocket endpoints that run live calls.

    WS   /ws/call/{task_id}?enforce_hours=true   browser call page (the default "phone")
    GET  /sim/utterance?text=...                  WAV of a customer line (Piper, a different voice),
                                                  used by the page's "simulated customer" mode
    POST /twilio/voice                            TwiML webhook   } only when TELEPHONY_MODE=twilio,
    WS   /twilio/media                            Media Streams   } and nothing here ever dials out
    GET  /health

Run:  uvicorn callpilot.voice.server:app --port 8206
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
import wave
from contextlib import asynccontextmanager
from functools import lru_cache

from fastapi import FastAPI, Query, Request, Response, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger

from ..campaigns.service import start_call
from ..config import get_settings
from ..db import init_db
from ..telephony import twilio as tw
from .pipeline import run_call
from .serializer import BrowserPCMSerializer

# Pipecat logs every transcription and TTS sentence at DEBUG. Those lines hold unredacted customer
# speech and, after verification, account details, so the default level is INFO (LOG_LEVEL=DEBUG to debug).
logger.remove()
logger.add(sys.stderr, level=get_settings().log_level.upper())


@asynccontextmanager
async def lifespan(_app):
    init_db()  # create tables if missing (idempotent)
    yield


app = FastAPI(title="CallPilot voice server", lifespan=lifespan)
ALLOWED_ORIGINS = {get_settings().web_origin, "http://127.0.0.1:3106"}
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(ALLOWED_ORIGINS),
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict:
    s = get_settings()
    return {
        "ok": True,
        "llm": s.resolved_llm_provider,
        "stt": s.stt_provider,
        "tts": s.tts_provider,
        "telephony": s.telephony_mode,
    }


@app.websocket("/ws/call/{task_id}")
async def browser_call(websocket: WebSocket, task_id: int, enforce_hours: bool = Query(True)):
    # CORS does not cover websockets: without this, any page the operator visits could start a call.
    # Non-browser clients send no Origin header; browsers always do.
    origin = websocket.headers.get("origin")
    if origin and origin not in ALLOWED_ORIGINS:
        await websocket.close(code=1008)
        return
    if not get_settings().allow_hours_override:
        enforce_hours = True  # the page's "local test" switch is honoured only when the server allows it
    await websocket.accept()
    try:
        start = await asyncio.to_thread(start_call, task_id, "browser", enforce_hours=enforce_hours)
    except LookupError as e:
        await websocket.send_text(json.dumps({"type": "error", "detail": str(e)}))
        await websocket.close()
        return
    if not start.decision.allowed:
        # The gate said no: tell the page why, and do not start a pipeline at all.
        await websocket.send_text(
            json.dumps({"type": "blocked", "rule": start.decision.rule, "reason": start.decision.reason})
        )
        await websocket.close()
        return
    await websocket.send_text(
        json.dumps(
            {
                "type": "call_started",
                "call_id": start.call_id,
                "customer": start.ctx.customer_name,
                "campaign": start.ctx.campaign_kind,
            }
        )
    )
    await run_call(websocket, start, BrowserPCMSerializer())


@lru_cache(maxsize=1)
def _customer_voice():
    """A second Piper voice for the simulated customer, so the two sides sound different."""
    from piper_tts import PiperVoice

    path = get_settings().models_dir / "piper" / "en_US-ryan-medium.onnx"
    return PiperVoice.load(str(path))


def synth_customer_wav(text: str, rate: int = 16000) -> bytes:
    import numpy as np

    voice = _customer_voice()
    pcm = b"".join(chunk.audio_int16_bytes for chunk in voice.synthesize(text))
    src_rate = voice.config.sample_rate
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if src_rate != rate:  # simple linear resample is fine for a test signal
        n = int(len(audio) * rate / src_rate)
        audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(audio.astype(np.int16).tobytes())
    return buf.getvalue()


@app.get("/sim/utterance")
async def sim_utterance(text: str = Query(..., max_length=400)) -> Response:
    try:
        wav = await asyncio.to_thread(synth_customer_wav, text)
    except Exception as e:  # models missing etc.
        logger.warning(f"sim utterance failed: {e}")
        return Response(status_code=503, content=f"Customer voice unavailable: {e}")
    return Response(content=wav, media_type="audio/wav")


# ---------------------------------------------------------------- Twilio (stub mode)


@app.post("/twilio/voice")
async def twilio_voice(request: Request, task_id: int = Query(...)) -> Response:
    s = get_settings()
    if s.telephony_mode != "twilio":
        return Response(status_code=403, content="Telephony disabled (TELEPHONY_MODE=browser).")
    form = dict(await request.form())
    if not tw.validate_signature(str(request.url), form, request.headers.get("X-Twilio-Signature", "")):
        return Response(status_code=403, content="Bad signature")
    ws_url = s.public_base_url.replace("https://", "wss://").rstrip("/") + "/twilio/media"
    return Response(content=tw.twiml_connect_stream(ws_url, task_id), media_type="application/xml")


@app.websocket("/twilio/media")
async def twilio_media(websocket: WebSocket):
    s = get_settings()
    await websocket.accept()
    if s.telephony_mode != "twilio":
        await websocket.close(code=1008)
        return
    from pipecat.serializers.twilio import TwilioFrameSerializer

    # Twilio sends "connected" then "start" before any audio.
    try:
        first = json.loads(await websocket.receive_text())
        start_msg = first if first.get("event") == "start" else json.loads(await websocket.receive_text())
        ids = tw.parse_media_start(start_msg)
    except (ValueError, KeyError, TypeError, AttributeError):
        await websocket.close(code=1003)
        return
    if not ids.get("task_id"):
        await websocket.close(code=1008)
        return
    start = await asyncio.to_thread(start_call, ids["task_id"], "twilio")
    if not start.decision.allowed:
        await websocket.close(code=1008)
        return
    serializer = TwilioFrameSerializer(
        stream_sid=ids["stream_sid"],
        call_sid=ids["call_sid"],
        account_sid=s.twilio_account_sid,
        auth_token=s.twilio_auth_token,
    )
    await run_call(websocket, start, serializer)
