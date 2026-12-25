"""Wire format between the browser call page and the voice server.

Deliberately the simplest thing that works, so you can read the browser
side (web/lib/callClient.ts) and this file together:

  browser -> server
    binary frame      raw PCM16 little-endian, mono, 16 kHz (mic audio)
    text frame JSON   {"type": "user_text", "text": "..."}  typed input, skips STT
                      {"type": "hangup"}

  server -> browser
    binary frame      raw PCM16 mono at the pipeline output rate (agent voice)
    text frame JSON   {"type": "interrupt"}  barge-in: drop any queued audio now
                      {"type": "transcript" | "state" | "tool" | "compliance" | ...}

A phone carrier would use a different serializer (see telephony/twilio.py,
which plugs Pipecat's TwilioFrameSerializer into the same pipeline). That is
the point of the serializer layer: the pipeline does not change per channel.
"""

from __future__ import annotations

import json

from pipecat.frames.frames import (
    EndFrame,
    Frame,
    InputAudioRawFrame,
    InterruptionFrame,
    OutputAudioRawFrame,
    OutputTransportMessageFrame,
    OutputTransportMessageUrgentFrame,
    TranscriptionFrame,
)
from pipecat.serializers.base_serializer import FrameSerializer
from pipecat.utils.time import time_now_iso8601

IN_RATE = 16000


MAX_TEXT = 1000  # characters per typed customer turn


class BrowserPCMSerializer(FrameSerializer):
    def __init__(self):
        super().__init__(FrameSerializer.InputParams(audio_in_sample_rate=IN_RATE))

    async def serialize(self, frame: Frame) -> list[str | bytes]:
        if isinstance(frame, OutputAudioRawFrame):
            return [frame.audio]
        if isinstance(frame, InterruptionFrame):
            return [json.dumps({"type": "interrupt"})]
        if isinstance(frame, (OutputTransportMessageFrame, OutputTransportMessageUrgentFrame)):
            if self.should_ignore_frame(frame):
                return []
            return [json.dumps(frame.message, default=str)]
        return []

    async def deserialize(self, data: str | bytes) -> list[Frame]:
        if isinstance(data, (bytes, bytearray)):
            if len(data) < 2:
                return []
            return [InputAudioRawFrame(audio=bytes(data), sample_rate=IN_RATE, num_channels=1)]
        try:
            msg = json.loads(data)
        except (TypeError, ValueError):
            return []
        if not isinstance(msg, dict):
            return []
        text = msg.get("text")
        if msg.get("type") == "user_text" and isinstance(text, str) and text.strip():
            # Typed input goes straight to the agent as if STT had produced it (capped like a long utterance).
            return [TranscriptionFrame(text=text.strip()[:MAX_TEXT], user_id="browser", timestamp=time_now_iso8601())]
        if msg.get("type") == "hangup":
            return [EndFrame()]
        return []
