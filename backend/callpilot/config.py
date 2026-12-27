"""All runtime settings, read from environment variables (or a .env file).

Every switch that changes behaviour lives here so you can see the whole
surface area in one place. Defaults are chosen so the project runs on a
laptop with no accounts, no GPU and no Docker:

* LLM_PROVIDER=auto  -> Claude if ANTHROPIC_API_KEY is set, else the offline fake.
* STT_PROVIDER=whisper (faster-whisper, local), TTS_PROVIDER=piper (local).
* DATABASE_URL defaults to a SQLite file; docker-compose points it at Postgres.
* TELEPHONY_MODE=browser. "twilio" only builds payloads; it never dials.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]  # the callpilot/ folder


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(ROOT / ".env"), extra="ignore")

    # --- storage -----------------------------------------------------------
    database_url: str = f"sqlite:///{(ROOT / 'data' / 'callpilot.db').as_posix()}"
    recordings_dir: Path = ROOT / "data" / "recordings"
    models_dir: Path = ROOT / "models"

    # --- ports (fixed by the portfolio plan) -------------------------------
    api_port: int = 8106
    voice_port: int = 8206
    web_origin: str = "http://localhost:3106"
    # The browser call page can skip the calling-hours check for local test calls (?enforce_hours=false).
    # Set ALLOW_HOURS_OVERRIDE=false in any shared deployment so only the server decides.
    allow_hours_override: bool = True
    # INFO keeps raw transcripts out of logs; DEBUG shows Pipecat's per-frame lines (they contain PII).
    log_level: str = "INFO"
    # A model that goes silent this long fails the turn; the agent apologises instead of leaving dead air.
    llm_timeout_s: float = 60.0
    # The same limit on a live call, where silence is felt at once. A failed turn gets an apology; two in a row
    # get a callback booked (agent/session.py).
    voice_llm_timeout_s: float = 15.0
    # Seconds of silence after the agent stops talking before it asks "Are you still there?"; the same again
    # with no answer ends the call (outcome no_outcome, retried later).
    silence_timeout_s: float = 10.0

    # --- LLM ----------------------------------------------------------------
    # auto = anthropic if ANTHROPIC_API_KEY is set, else claude_code if the `claude` CLI is
    # installed (your Claude Code login), else the offline fake.
    llm_provider: str = "auto"  # auto | claude_code | anthropic | fake
    anthropic_api_key: str | None = None
    llm_model: str = "claude-sonnet-5-6"  # Messages API model id (anthropic provider)
    claude_code_model: str = "opus"  # alias or id for the claude_code provider
    claude_code_cli_path: str | None = None  # optional; default: SDK's bundled CLI, else `claude` on PATH
    # Model for the live voice turn loop. Empty = same as the provider's model.
    # Opus through the CLI is too slow for conversation; see DECISIONS.md D11.
    voice_llm_model: str = "haiku"
    llm_max_tokens: int = 300

    # --- speech -------------------------------------------------------------
    stt_provider: str = "whisper"  # whisper | deepgram | fake
    whisper_model: str = "base.en"
    tts_provider: str = "piper"  # piper | kokoro | elevenlabs | fake
    piper_voice: str = "en_US-lessac-medium"
    kokoro_voice: str = "af_heart"
    deepgram_api_key: str | None = None
    elevenlabs_api_key: str | None = None
    elevenlabs_voice_id: str = "21m00Tcm4TlvDq8ikWAM"

    # --- telephony ------------------------------------------------------------
    telephony_mode: str = "browser"  # browser | twilio (stub: builds payloads, never dials)
    twilio_account_sid: str | None = None
    twilio_auth_token: str | None = None
    twilio_from_number: str | None = None
    public_base_url: str = "https://example.invalid"

    # --- compliance knobs -----------------------------------------------------
    calling_window_start_hour: int = 9  # local time of the callee, inclusive
    calling_window_end_hour: int = 20  # exclusive (8 pm). TCPA allows 8am-9pm; we are stricter.
    max_attempts_per_task: int = 3
    min_hours_between_attempts: int = 4
    # A policy whose task of a kind finished (renewed, declined, wants_human, wrong_person) is not queued for that
    # kind again for this many days, even in a new campaign.
    recontact_days: int = 30
    # Circuit breaker (D19): pause a campaign after this many calls in a row end in a speech-engine failure.
    engine_failures_to_pause: int = 3
    max_verification_attempts: int = 2
    company_name: str = "Harborview Mutual"
    agent_name: str = "Riley"
    human_queue_name: str = "Harborview service desk"

    @property
    def resolved_llm_provider(self) -> str:
        if self.llm_provider != "auto":
            return self.llm_provider
        if self.anthropic_api_key or os.getenv("ANTHROPIC_API_KEY"):
            return "anthropic"
        import shutil

        return "claude_code" if shutil.which("claude") else "fake"


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.recordings_dir.mkdir(parents=True, exist_ok=True)
    if s.database_url.startswith("sqlite"):
        (ROOT / "data").mkdir(exist_ok=True)
    return s
