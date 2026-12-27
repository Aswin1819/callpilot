"""Build and run the real-time voice pipeline for one call.

    transport.input()          bytes from the browser (or Twilio) -> InputAudioRawFrame
    VADProcessor(Silero)       speech start/stop -> VADUser{Started,Stopped}SpeakingFrame
    STT                        faster-whisper transcribes each VAD segment -> TranscriptionFrame
    AgentBrainProcessor        CallSession: rules -> Claude -> guard -> TTSSpeakFrame per sentence
    TTS                        Piper synthesises each sentence -> TTSAudioRawFrame
    transport.output()         paces audio out in real time; emits BotStarted/StoppedSpeaking
    AudioBufferProcessor       records both sides (only while the customer consents)

The serializer is the only channel-specific part: BrowserPCMSerializer for
the local call page, TwilioFrameSerializer for phone calls.

Engine failures (D19): Pipecat services report errors as ErrorFrames that
travel upstream to the worker. ``on_pipeline_error`` maps the frame's
processor to "stt" or "tts" and hands it to the brain, which ends the call
politely (or, for a first STT error, asks the customer to repeat). An
engine that fails to *load* ends the attempt before any audio. Both are
recorded as ``no_outcome`` with metrics["engine_failure"], which feeds the
campaign circuit breaker in campaigns/service.py.
"""

from __future__ import annotations

import asyncio
import wave
from datetime import datetime

from fastapi import WebSocket
from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.serializers.base_serializer import FrameSerializer
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport
from pipecat.workers.runner import WorkerRunner

from ..agent.llm import get_llm
from ..agent.session import CallSession
from ..agent.store import CallStore
from ..campaigns.service import StartResult, finish_call
from ..config import get_settings
from .brain_processor import AgentBrainProcessor
from .providers import make_stt, make_tts

SAMPLE_RATE = 16000

# VAD tuning. stop_secs is the pause that ends the customer's turn: shorter feels
# snappier but cuts people off mid-thought ("my ZIP is... 1 0 0 2 7").
VAD = VADParams(confidence=0.7, start_secs=0.2, stop_secs=0.6, min_volume=0.6)


async def run_call(
    websocket: WebSocket, start: StartResult, serializer: FrameSerializer, *, llm=None, stt=None, tts=None
) -> dict:
    """Run one call to completion. Returns the call's metrics."""
    s = get_settings()
    ctx = start.ctx
    assert ctx is not None and start.call_id is not None
    store = CallStore(start.call_id, ctx.task_id)
    if llm is None:
        provider = s.resolved_llm_provider
        # Through the Claude Code CLI a big model is too slow for a live conversation,
        # so the voice loop uses VOICE_LLM_MODEL (default haiku). See DECISIONS.md D11.
        if provider == "claude_code":
            from ..agent.claude_code import ClaudeCodeLLM
            from ..agent.tools import tools_for

            # Pre-warmed: the next CLI process starts while the current turn runs, and the first
            # one starts now, during the greeting. Hides most of the process start-up.
            llm = ClaudeCodeLLM(model=s.voice_llm_model or None, prewarm=True, timeout_s=s.voice_llm_timeout_s)
            llm.warm_up(tools_for(False, False), tools_for(True, False))  # before and after verification
        elif provider == "anthropic":
            from ..agent.llm import AnthropicLLM

            llm = AnthropicLLM(timeout_s=s.voice_llm_timeout_s)
        else:
            llm = get_llm(provider)
    session = CallSession(ctx, llm, store)

    # Model loading is CPU-bound and blocking; keep it off the event loop.
    try:
        stt = stt or await asyncio.to_thread(make_stt, s)
        tts = tts or await asyncio.to_thread(make_tts, s)
    except Exception as e:  # a model file missing, a provider key rejected...
        return await _engine_failed_to_start(websocket, start, store, session, llm, e)

    recorder = AudioBufferProcessor(num_channels=2, auto_start_recording=True)  # L = customer, R = agent
    chunks: list[bytes] = []
    rec = {"enabled": True, "rate": SAMPLE_RATE}

    def on_recording_change(enabled: bool) -> None:
        if not enabled:  # customer objected: stop and throw away what we have
            rec["enabled"] = False
            chunks.clear()
            asyncio.get_running_loop().create_task(recorder.stop_recording())

    @recorder.event_handler("on_audio_data")
    async def on_audio_data(_buf, audio: bytes, sample_rate: int, num_channels: int):
        if rec["enabled"]:
            chunks.append(audio)
            rec["rate"] = sample_rate

    brain = AgentBrainProcessor(session, on_recording_change=on_recording_change, silence_timeout_s=s.silence_timeout_s)
    transport = FastAPIWebsocketTransport(
        websocket,
        FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_in_sample_rate=SAMPLE_RATE,
            audio_out_sample_rate=SAMPLE_RATE,
            serializer=serializer,
            session_timeout=900,
        ),
    )
    pipeline = Pipeline(
        [
            transport.input(),
            VADProcessor(vad_analyzer=SileroVADAnalyzer(params=VAD)),
            stt,
            brain,
            tts,
            transport.output(),
            recorder,
        ]
    )
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(audio_in_sample_rate=SAMPLE_RATE, audio_out_sample_rate=SAMPLE_RATE, enable_metrics=True),
        enable_rtvi=False,
        idle_timeout_secs=120,
    )

    @worker.event_handler("on_pipeline_error")
    async def on_pipeline_error(_w, frame):
        engine = "stt" if frame.processor is stt else "tts" if frame.processor is tts else None
        logger.warning(f"call {start.call_id}: pipeline error from {engine or frame.processor}: {frame.error}")
        if engine:
            await brain.engine_failed(engine, type(frame.exception).__name__ if frame.exception else "error frame")

    @transport.event_handler("on_client_disconnected")
    async def on_disconnected(_t, _ws):
        logger.info(f"call {start.call_id}: client disconnected")
        await worker.cancel()

    try:
        runner = WorkerRunner(handle_sigint=False)
        await runner.add_workers(worker)
        await runner.run()
    finally:
        session.hang_up()  # no-op if an outcome was reached
        if hasattr(llm, "aclose"):
            await llm.aclose()  # stop a pre-warmed spare process, if any
        metrics = brain.metrics()
        if rec["enabled"] and chunks and session.recording_consent is not False:
            path = s.recordings_dir / f"call-{start.call_id}-{datetime.now():%Y%m%d-%H%M%S}.wav"
            with wave.open(str(path), "wb") as w:
                w.setnchannels(2)
                w.setsampwidth(2)
                w.setframerate(rec["rate"])
                w.writeframes(b"".join(chunks))
            store.update_call(recording_path=path.name)
        elif session.recording_consent is False:
            store.add_event("recording_discarded", "No audio kept: customer declined recording.")
        await asyncio.to_thread(
            finish_call, start.call_id, session.outcome or "no_outcome", session.outcome_notes, metrics
        )
        logger.info(f"call {start.call_id} finished: outcome={session.outcome} metrics={metrics}")
    return metrics


async def _engine_failed_to_start(
    websocket, start: StartResult, store: CallStore, session: CallSession, llm, exc
) -> dict:
    """STT or TTS could not be created: tell the page, close the attempt as no_outcome, retry later."""
    import json

    logger.error(f"call {start.call_id}: speech engine failed to start: {exc}")
    store.add_event(
        "engine_failure", f"Speech engine failed to start ({type(exc).__name__}); no audio, retried later.", "warn"
    )
    session.ended, session.outcome = True, "no_outcome"
    if hasattr(llm, "aclose"):
        await llm.aclose()
    metrics = {"engine_failure": "startup"}
    await asyncio.to_thread(finish_call, start.call_id, "no_outcome", "Speech engine failed to start.", metrics)
    try:
        await websocket.send_text(
            json.dumps({"type": "error", "detail": "Speech engine unavailable; the call will be retried."})
        )
        await websocket.close()
    except Exception:  # the page may already be gone
        pass
    return metrics
