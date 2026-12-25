"""Speech provider factories: local/free by default, paid adapters by env var.

    STT_PROVIDER = whisper (default, faster-whisper on CPU) | deepgram | fake
    TTS_PROVIDER = piper (default)  | kokoro | elevenlabs | fake

Every option returns a standard Pipecat service, so the pipeline in
pipeline.py is identical whichever you pick. That is the main reason to
build on a framework: provider swaps are one line, not a rewrite.

The ``fake`` engines need no models at all. FakeSTT never hears audio (use
the call page's text box, which sends transcripts directly); FakeTTS emits
silence sized to the text, so timing, barge-in and recording still work.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path

from pipecat.frames.frames import ErrorFrame, Frame, TTSAudioRawFrame
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.services.tts_service import TTSService

from ..config import Settings, get_settings

# Biases Whisper toward the words that matter on these calls (digits, months, "ZIP").
WHISPER_PROMPT = (
    "Insurance phone call. Yes, this is she. My date of birth is March 14th, 1984. "
    "ZIP code 10027. Please stop calling. Call me back tomorrow. Talk to a person."
)


class FakeSTT(SegmentedSTTService):
    """Hears nothing. Typed text from the call page arrives as TranscriptionFrames directly."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame, None]:
        if False:  # pragma: no cover - generator with no output
            yield


class FakeTTS(TTSService):
    """Emits silence: ~60 ms per word, in 20 ms chunks, at the pipeline output rate."""

    def __init__(self, **kwargs):
        super().__init__(push_start_frame=True, push_stop_frames=True, **kwargs)

    def can_generate_metrics(self) -> bool:
        return True

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        rate = self.sample_rate or 16000
        n_chunks = max(5, len(text.split()) * 3)
        chunk = b"\x00\x00" * (rate // 50)
        for _ in range(n_chunks):
            yield TTSAudioRawFrame(audio=chunk, sample_rate=rate, num_channels=1, context_id=context_id)


def _whisper_model_path(s: Settings) -> str:
    """Use the copy fetched by scripts/download_models.py if present, else let faster-whisper download it."""
    root = s.models_dir / "whisper" / f"models--Systran--faster-whisper-{s.whisper_model}" / "snapshots"
    if root.exists():
        snaps = sorted(p for p in root.iterdir() if p.is_dir())
        if snaps:
            return str(snaps[-1])
    return s.whisper_model


def _fast_whisper_cls():
    """WhisperSTTService tuned for phone turns: greedy decoding, no timestamps.

    Pipecat's default uses beam search (beam_size=5). On a laptop CPU, greedy
    decoding (beam_size=1) is roughly 2x faster and, for short utterances like
    "March 14th, 1984, ZIP 10027", gave the same text in our tests.
    """
    import functools

    from pipecat.services.whisper.stt import WhisperSTTService

    class FastWhisperSTTService(WhisperSTTService):
        def _load(self):
            super()._load()
            if self._model is not None:
                self._model.transcribe = functools.partial(
                    self._model.transcribe, beam_size=1, without_timestamps=True, condition_on_previous_text=False
                )

    return FastWhisperSTTService


def make_stt(s: Settings | None = None):
    s = s or get_settings()
    if s.stt_provider == "whisper":
        WhisperSTTService = _fast_whisper_cls()

        return WhisperSTTService(
            device="cpu",
            compute_type="int8",
            settings=WhisperSTTService.Settings(
                model=_whisper_model_path(s), initial_prompt=WHISPER_PROMPT, no_speech_prob=0.6
            ),
        )
    if s.stt_provider == "deepgram":
        from pipecat.services.deepgram.stt import DeepgramSTTService

        if not s.deepgram_api_key:
            raise RuntimeError("STT_PROVIDER=deepgram needs DEEPGRAM_API_KEY")
        return DeepgramSTTService(api_key=s.deepgram_api_key)
    if s.stt_provider == "fake":
        return FakeSTT()
    raise ValueError(f"Unknown STT_PROVIDER {s.stt_provider!r}")


def make_tts(s: Settings | None = None):
    s = s or get_settings()
    if s.tts_provider == "piper":
        from pipecat.services.piper.tts import PiperTTSService

        return PiperTTSService(
            settings=PiperTTSService.Settings(voice=s.piper_voice), download_dir=Path(s.models_dir) / "piper"
        )
    if s.tts_provider == "kokoro":
        from pipecat.services.kokoro.tts import KokoroTTSService

        kdir = Path(s.models_dir) / "kokoro"
        kdir.mkdir(parents=True, exist_ok=True)
        return KokoroTTSService(
            settings=KokoroTTSService.Settings(voice=s.kokoro_voice),
            model_path=str(kdir / "kokoro-v1.0.onnx"),
            voices_path=str(kdir / "voices-v1.0.bin"),
        )
    if s.tts_provider == "elevenlabs":
        from pipecat.services.elevenlabs.tts import ElevenLabsTTSService

        if not s.elevenlabs_api_key:
            raise RuntimeError("TTS_PROVIDER=elevenlabs needs ELEVENLABS_API_KEY")
        return ElevenLabsTTSService(
            api_key=s.elevenlabs_api_key, settings=ElevenLabsTTSService.Settings(voice=s.elevenlabs_voice_id)
        )
    if s.tts_provider == "fake":
        return FakeTTS()
    raise ValueError(f"Unknown TTS_PROVIDER {s.tts_provider!r}")


__all__ = ["ErrorFrame", "FakeSTT", "FakeTTS", "make_stt", "make_tts"]
