"""Voice pipeline + telephony tests that run fully offline.

* The pipeline test runs the REAL Pipecat pipeline (transport, VAD, brain, TTS,
  output, recorder) over a real websocket, with the fake STT/TTS/LLM. Typed
  text stands in for speech, so no models are needed. It proves the wiring:
  opening is spoken, turns flow, the call ends itself and is persisted.
* The audio test (marked ``audio``) uses faster-whisper + Piper and is skipped
  when the models are not downloaded.
* Twilio tests check the stub builds correct payloads and can never dial.
"""

import asyncio
import json
import os
import socket
import threading
import time

import pytest
import uvicorn
from helpers import task_for

from callpilot.config import get_settings
from callpilot.db import Call, session
from callpilot.telephony import twilio as tw


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def voice_server(monkeypatch):
    monkeypatch.setenv("STT_PROVIDER", "fake")
    monkeypatch.setenv("TTS_PROVIDER", "fake")
    get_settings.cache_clear()
    from callpilot.voice.server import app

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield port
    server.should_exit = True
    th.join(timeout=5)
    get_settings.cache_clear()


async def _talk(port, task_id, lines, enforce_hours=False):
    import websockets

    events, audio = [], 0
    url = f"ws://127.0.0.1:{port}/ws/call/{task_id}?enforce_hours={'true' if enforce_hours else 'false'}"
    async with websockets.connect(url) as ws:

        async def reader():
            nonlocal audio
            async for msg in ws:
                if isinstance(msg, bytes):
                    audio += len(msg)
                else:
                    events.append(json.loads(msg))

        r = asyncio.create_task(reader())
        await asyncio.sleep(1.0)
        for line in lines:
            await ws.send(json.dumps({"type": "user_text", "text": line}))
            await asyncio.sleep(1.5)
        try:
            await asyncio.wait_for(r, 20)
        except TimeoutError:
            r.cancel()
    return events, audio


async def test_full_pipeline_call_over_websocket(voice_server):
    tid = task_for("Maria Delgado", "renewal_reminder")
    events, audio_bytes = await _talk(
        voice_server, tid, ["Yes, this is Maria.", "March 14th, 1984, zip 10027.", "Yes please text me the link."]
    )
    types = [e["type"] for e in events]
    assert types[0] == "call_started"
    assert "ended" in types, types
    assert any(e["type"] == "outcome" and e["outcome"] == "renewed" for e in events)
    assert audio_bytes > 0, "agent audio (fake TTS silence) should reach the client"
    first_agent = next(e["text"] for e in events if e["type"] == "transcript" and e["speaker"] == "agent")
    assert "AI assistant" in first_agent and "recorded" in first_agent
    await asyncio.sleep(0.5)
    with session() as s:
        call = s.query(Call).order_by(Call.id.desc()).first()
        assert call.outcome == "renewed" and call.channel == "browser" and call.ended_at
        assert "ttfa_ms" in call.metrics


async def test_gate_blocks_call_before_pipeline_starts(voice_server):
    from callpilot.db import CallTask, DoNotCall

    tid = task_for("Maria Delgado", "renewal_reminder")
    with session() as s:
        s.add(DoNotCall(phone=s.get(CallTask, tid).customer.phone, reason="test", source="internal"))
    events, audio = await _talk(voice_server, tid, [])
    assert events[0]["type"] == "blocked" and events[0]["rule"] == "dnc"
    assert audio == 0


# ---------------------------------------------------------------- real speech (optional)

MODELS = get_settings().models_dir


@pytest.mark.audio
@pytest.mark.skipif(
    not (MODELS / "piper" / "en_US-lessac-medium.onnx").exists() or not (MODELS / "whisper").exists(),
    reason="local speech models not downloaded",
)
def test_whisper_hears_piper():
    """Round trip: Piper speaks a verification answer, faster-whisper transcribes it, our parser extracts it."""
    import io
    import wave

    import numpy as np
    from faster_whisper import WhisperModel

    from callpilot.agent import spoken
    from callpilot.voice.providers import _whisper_model_path
    from callpilot.voice.server import synth_customer_wav

    wav = synth_customer_wav(
        "My date of birth is March fourteenth, nineteen eighty four. My zip is one zero zero two seven."
    )
    with wave.open(io.BytesIO(wav)) as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    model = WhisperModel(_whisper_model_path(get_settings()), device="cpu", compute_type="int8")
    segs, _ = model.transcribe(pcm, beam_size=1, language="en")
    text = " ".join(s.text for s in segs)
    assert spoken.find_date(text) == "1984-03-14", text
    assert spoken.find_zip(text) == "10027", text


# ---------------------------------------------------------------- telephony stub


def test_twilio_request_is_built_but_never_sent():
    req = tw.build_outbound_call_request("+12125550101", 7)
    assert req.data["To"] == "+12125550101"
    assert req.data["MachineDetection"] == "Enable"
    assert "task_id=7" in req.data["Url"]
    with pytest.raises(tw.RealCallsDisabled):
        tw.place_call("+12125550101", 7)


def test_twilio_refuses_and_flags_non_fictional_numbers():
    with pytest.raises(tw.RealCallsDisabled, match="not a fictional"):
        tw.place_call("+14155551234", 1)


def test_twiml_connects_media_stream():
    xml = tw.twiml_connect_stream("wss://example.invalid/twilio/media", 3)
    assert "<Connect><Stream" in xml and 'name="task_id"' in xml and 'value="3"' in xml


def test_twilio_signature_validation():
    from twilio.request_validator import RequestValidator

    url, params, token = "https://example.invalid/twilio/voice?task_id=1", {"CallSid": "CA123"}, "secret"
    sig = RequestValidator(token).compute_signature(url, params)
    assert tw.validate_signature(url, params, sig, token)
    assert not tw.validate_signature(url, params, "forged", token)
    assert not tw.validate_signature(url, params, sig, None) or os.getenv("TWILIO_AUTH_TOKEN")


def test_call_status_mapping():
    assert tw.map_call_status("busy") == "retry_later"
    assert tw.map_call_status("no-answer") == "retry_later"
    assert tw.map_call_status("completed", "machine_start") == "retry_later"  # never leave details on voicemail
    assert tw.map_call_status("failed") == "give_up"


def test_media_start_parsing():
    msg = {"event": "start", "start": {"streamSid": "MZ1", "callSid": "CA1", "customParameters": {"task_id": "5"}}}
    assert tw.parse_media_start(msg) == {"stream_sid": "MZ1", "call_sid": "CA1", "task_id": 5}


def test_twilio_serializer_roundtrip():
    """Pipecat's Twilio serializer turns a Twilio media message into 16 kHz PCM for our pipeline."""
    import base64

    from pipecat.frames.frames import InputAudioRawFrame
    from pipecat.serializers.twilio import TwilioFrameSerializer

    async def go():
        ser = TwilioFrameSerializer(stream_sid="MZ1", params=TwilioFrameSerializer.InputParams(auto_hang_up=False))
        await ser.setup(_fake_setup())  # the serializer only reads the pipeline's input sample rate
        mulaw_silence = base64.b64encode(b"\xff" * 160).decode()  # 20 ms of 8 kHz mu-law
        frames = await ser.deserialize(json.dumps({"event": "media", "media": {"payload": mulaw_silence}}))
        return frames

    frames = asyncio.run(go())
    frames = frames if isinstance(frames, list) else [frames]
    assert isinstance(frames[0], InputAudioRawFrame)
    assert frames[0].sample_rate == 16000


def _fake_setup():
    class S:
        audio_in_sample_rate = 16000
        audio_out_sample_rate = 16000

    return S()


def test_browser_call_websocket_rejects_foreign_origin():
    """CORS does not apply to websockets, so the voice server checks Origin itself."""
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    from callpilot.voice.server import app

    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect("/ws/call/1", headers={"origin": "https://evil.example"}) as ws:
                ws.receive_text()
        assert exc.value.code == 1008
    with session() as s:
        assert s.query(Call).count() == 0  # refused before any call or attempt was recorded
