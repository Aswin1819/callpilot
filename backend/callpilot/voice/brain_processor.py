"""AgentBrainProcessor: where Pipecat's frames meet our CallSession.

Pipecat moves *frames* through a chain of processors. Our pipeline is:

    mic -> transport.input -> VAD -> STT -> [AgentBrainProcessor] -> TTS -> transport.output -> speaker
                                                                                  \\-> recorder

This processor receives, from upstream and downstream:
  * VADUserStartedSpeakingFrame / VADUserStoppedSpeakingFrame (Silero VAD)
  * TranscriptionFrame (finished STT segment, or typed text from the page)
  * BotStartedSpeakingFrame / BotStoppedSpeakingFrame (sent *upstream* by the
    output transport when agent audio actually starts/stops playing)

and it sends downstream:
  * TTSSpeakFrame per sentence, as soon as CallSession yields it
  * OutputTransportMessageUrgentFrame with live events for the call page
  * an InterruptionFrame broadcast on barge-in, which makes the TTS drop its
    queue, the output transport drop buffered audio, and the browser flush
    its playback buffer (the serializer turns it into {"type": "interrupt"})

Two policies worth noticing:
  1. The opening (AI disclosure + recording notice) cannot be interrupted.
     If the customer talks over it, we still finish it: a disclosure that
     got cut off is not a disclosure. Everything after it is interruptible.
  2. Latency is measured where the customer feels it: from the end of their
     speech (VAD stop) to the first agent audio leaving the server.
"""

from __future__ import annotations

import asyncio
import statistics
import time

from loguru import logger
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    CancelFrame,
    EndFrame,
    EndWorkerFrame,
    Frame,
    OutputTransportMessageUrgentFrame,
    StartFrame,
    TranscriptionFrame,
    TTSSpeakFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from ..agent.session import CallSession


def _pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return round(values[0], 1)
    return round(statistics.quantiles(values, n=100, method="inclusive")[int(p) - 1], 1)


class AgentBrainProcessor(FrameProcessor):
    def __init__(
        self,
        session: CallSession,
        on_recording_change=None,
        end_grace_s: float = 0.8,
        silence_timeout_s: float = 0.0,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.session = session
        self.session.on_event = self._enqueue_event
        self._on_recording_change = on_recording_change
        self._end_grace_s = end_grace_s

        self._events: asyncio.Queue[dict] = asyncio.Queue()
        self._event_task: asyncio.Task | None = None
        self._respond_task: asyncio.Task | None = None
        self._end_task: asyncio.Task | None = None
        self._silence_s = silence_timeout_s  # 0 = no silence check-ins
        self._silence_task: asyncio.Task | None = None

        self._opening_done = False
        self._bot_speaking = False
        self._user_stopped_at: float | None = None
        self._turn_t0: float | None = None  # latency baseline for the current turn
        self._awaiting_first_audio = False
        self._ending = False

        # metrics (milliseconds)
        self.ttfa_ms: list[float] = []  # end of user speech -> first agent audio
        self.stt_ms: list[float] = []  # end of user speech -> transcript available
        self.interruptions = 0

    # ---------------------------------------------------------------- events to the page
    def _enqueue_event(self, event: dict) -> None:
        self._events.put_nowait(event)
        if event.get("type") == "recording" and self._on_recording_change:
            self._on_recording_change(event.get("enabled"))

    async def _pump_events(self) -> None:
        while True:
            ev = await self._events.get()
            await self.push_frame(OutputTransportMessageUrgentFrame(message=ev))

    async def _send(self, **ev) -> None:
        await self.push_frame(OutputTransportMessageUrgentFrame(message={"call_id": self.session.ctx.call_id, **ev}))

    # ---------------------------------------------------------------- main frame handler
    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, StartFrame):
            await self.push_frame(frame, direction)
            self._event_task = self.create_task(self._pump_events())
            opening = self.session.start()
            await self.push_frame(TTSSpeakFrame(opening))
            return

        if isinstance(frame, (EndFrame, CancelFrame)):
            await self._stop_tasks()
            await self.push_frame(frame, direction)
            return

        if isinstance(frame, VADUserStartedSpeakingFrame):
            self._cancel_silence()
            self._user_stopped_at = None  # new speech: any earlier unmatched VAD stop is stale
            busy = self._bot_speaking or (self._respond_task and not self._respond_task.done())
            if busy and self._opening_done and not self._ending:
                await self._barge_in()
            await self.push_frame(frame, direction)
            return

        if isinstance(frame, VADUserStoppedSpeakingFrame):
            self._user_stopped_at = time.perf_counter()
            await self.push_frame(frame, direction)
            return

        if isinstance(frame, TranscriptionFrame):
            # Consumed here: the TTS must not speak the customer's words.
            text = frame.text.strip()
            if not text:
                return
            self._cancel_silence()
            if self._ending:  # saying goodbye: nothing more is said, but a late opt-out still counts
                self.session.late_utterance(text)
                return
            now = time.perf_counter()
            if self._user_stopped_at is not None:  # spoken: latency counts from the end of speech
                self.stt_ms.append((now - self._user_stopped_at) * 1000)
                self._turn_t0 = self._user_stopped_at
            else:  # typed: latency counts from arrival
                self._turn_t0 = now
            self._user_stopped_at = None  # consumed; the next turn needs a fresh VAD stop
            if self._respond_task and not self._respond_task.done():
                await self.cancel_task(self._respond_task)
            self._respond_task = self.create_task(self._respond(text))
            return

        if isinstance(frame, BotStartedSpeakingFrame):
            self._bot_speaking = True
            if self._awaiting_first_audio and self._turn_t0 is not None:
                self.ttfa_ms.append((time.perf_counter() - self._turn_t0) * 1000)
                self._awaiting_first_audio = False
                await self._send(type="latency", ttfa_ms=round(self.ttfa_ms[-1]))
            await self.push_frame(frame, direction)
            return

        if isinstance(frame, BotStoppedSpeakingFrame):
            self._bot_speaking = False
            if not self._opening_done:
                self._opening_done = True
            if self._ending and (self._end_task is None or self._end_task.done()):
                self._end_task = self.create_task(self._end_when_quiet())
            elif not self._ending and not (self._respond_task and not self._respond_task.done()):
                self._start_silence_timer()
            await self.push_frame(frame, direction)
            return

        await self.push_frame(frame, direction)

    # ---------------------------------------------------------------- conversation
    async def _respond(self, text: str) -> None:
        self._awaiting_first_audio = True
        try:
            async for sentence in self.session.respond(text):
                await self.push_frame(TTSSpeakFrame(sentence))
        except Exception as e:  # never let one bad turn kill the call silently
            logger.exception(f"agent turn failed: {e}")
            await self.push_frame(
                TTSSpeakFrame("Sorry, I'm having trouble on my end. I'll have someone call you back.")
            )
            self.session.hang_up()
        if self.session.ended:
            self._ending = True
            # Fallback in case the final BotStoppedSpeakingFrame never comes (e.g. no audio).
            self._end_task = self.create_task(self._end_when_quiet(max_wait=20.0))

    # ---------------------------------------------------------------- engine failures
    async def engine_failed(self, engine: str, detail: str = "") -> None:
        """Called by the pipeline when the STT or TTS service reports an ErrorFrame."""
        if self._ending:
            return
        if engine == "tts" and self._respond_task and not self._respond_task.done():
            await self.cancel_task(self._respond_task)  # the rest of this answer cannot be spoken anyway
        line = self.session.on_engine_failure(engine, detail)
        if line:
            await self.push_frame(TTSSpeakFrame(line))
        if self.session.ended:
            self._ending = True
            self._cancel_silence()
            # A broken TTS may never send BotStoppedSpeaking: cap the wait for the goodbye.
            self._end_task = self.create_task(self._end_when_quiet(max_wait=8.0))

    # ---------------------------------------------------------------- silence
    def _start_silence_timer(self) -> None:
        self._cancel_silence()
        if self._silence_s > 0:
            self._silence_task = asyncio.get_running_loop().create_task(self._silence_wait())

    def _cancel_silence(self) -> None:
        if self._silence_task and not self._silence_task.done() and self._silence_task is not asyncio.current_task():
            self._silence_task.cancel()
        self._silence_task = None

    async def _silence_wait(self) -> None:
        """No speech for silence_timeout_s after the agent stopped: check in, then hang up."""
        await asyncio.sleep(self._silence_s)
        if self._ending or self._bot_speaking:
            return
        line = self.session.on_silence()
        if line:
            await self.push_frame(TTSSpeakFrame(line))
        if self.session.ended:
            self._ending = True
            self._end_task = self.create_task(self._end_when_quiet(max_wait=20.0))

    async def _barge_in(self) -> None:
        logger.debug("barge-in: customer started talking over the agent")
        self.interruptions += 1
        if self._respond_task and not self._respond_task.done():
            await self.cancel_task(self._respond_task)
        await self.broadcast_interruption()
        self.session.mark_interrupted()
        self._awaiting_first_audio = False

    async def _end_when_quiet(self, max_wait: float = 0.0) -> None:
        """End the call once the goodbye has finished playing."""
        deadline = time.perf_counter() + max_wait
        while True:
            await asyncio.sleep(self._end_grace_s)
            if not self._bot_speaking:
                break
            if max_wait and time.perf_counter() > deadline:
                break
        await self._send(type="ended", outcome=self.session.outcome)
        await asyncio.sleep(0.2)  # let the message flush before the socket closes
        await self.push_frame(EndWorkerFrame(), FrameDirection.UPSTREAM)

    async def _stop_tasks(self) -> None:
        self._cancel_silence()
        for t in (self._respond_task, self._event_task):
            if t and not t.done():
                await self.cancel_task(t)
        if self._end_task and not self._end_task.done() and self._end_task is not asyncio.current_task():
            await self.cancel_task(self._end_task)

    # ---------------------------------------------------------------- metrics
    def metrics(self) -> dict:
        return {
            "ttfa_ms": [round(x) for x in self.ttfa_ms],
            "ttfa_p50_ms": _pct(self.ttfa_ms, 50),
            "ttfa_p95_ms": _pct(self.ttfa_ms, 95),
            "stt_ms": [round(x) for x in self.stt_ms],
            "llm_first_sentence_ms": self.session.turn_latencies_ms,
            "interruptions": self.interruptions,
            "llm": getattr(self.session.llm, "label", self.session.llm.name),
            "engine_failure": self.session.engine_failure,
        }
