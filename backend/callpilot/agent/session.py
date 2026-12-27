"""CallSession: the brain of one phone call, with no audio in it.

The same class runs in three places:
  * the voice pipeline (voice/brain_processor.py) - text in from STT, sentences out to TTS
  * the eval harness (evals/) - text in from an LLM playing a customer
  * unit tests - text in from a list

Each customer utterance goes through three layers (see compliance/detectors.py):

    1. hard rules     opt-out / human request / recording objection, decided in code
    2. the LLM        with a stage-specific prompt and only the tools that stage allows
    3. output guard   each sentence checked for account data before verification

``respond()`` is an async generator of *sentences*, not tokens. Sentences are
the unit the TTS speaks and the unit the guard checks, and yielding the first
one as soon as it is complete is what keeps time-to-first-audio low.

Call stages (``self.stage``):
    greeting -> verifying -> verified -> ended
                    \\-> verification_failed -> ended
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import AsyncIterator, Callable

from ..compliance import detectors
from ..config import get_settings
from . import prompts, spoken
from .context import CallContext
from .llm import LLMClient, TextDelta, ToolCall
from .store import CallStore
from .tools import allowed, tools_for

TERMINAL_OUTCOMES = {"renewed", "declined", "callback_scheduled", "wants_human", "wrong_person", "do_not_call"}
_SENTENCE_END = re.compile(r"(.+?[.!?])(\s+|$)", re.DOTALL)
LLM_ERROR_LINE = "Sorry, I'm having a technical problem on my end. Could you say that again?"
MAX_CUSTOMER_TURNS = 16
MAX_LLM_STEPS = 5
MAX_LLM_ERRORS = 2  # failed model turns in a row before the agent books a callback and ends the call


class CallSession:
    def __init__(
        self, ctx: CallContext, llm: LLMClient, store: CallStore, on_event: Callable[[dict], None] | None = None
    ):
        self.ctx = ctx
        self.llm = llm
        self.store = store
        self.settings = get_settings()
        self.on_event = on_event or (lambda e: None)

        self.stage = "greeting"
        self.verified = False
        self.verification_failed = False
        self.verification_attempts = 0
        self.recording_consent: bool | None = None  # None = notice given, no objection (yet)
        self.policy: dict | None = None
        self.purpose_explained = False
        self.outcome: str | None = None
        self.outcome_notes: str | None = None
        self.ended = False
        self.customer_turns = 0
        self.messages: list[dict] = []
        self.last_agent_turn_id: int | None = None
        self.turn_latencies_ms: list[int] = []  # user-text-in -> first sentence out (LLM part only)
        self.llm_errors = 0  # failed model turns in a row
        self.silence_prompts = 0  # "are you still there?" check-ins since the customer last spoke
        self.stt_failures = 0  # speech-to-text errors reported by the voice pipeline
        self.engine_failure: str | None = None  # "stt" | "tts" when a speech engine ended the call

    # ------------------------------------------------------------------ helpers
    def _emit(self, type_: str, **data) -> None:
        self.on_event({"type": type_, "call_id": self.ctx.call_id, **data})

    def _set_stage(self, stage: str) -> None:
        if stage != self.stage:
            self.stage = stage
            self.store.update_call(state=stage)
            self._emit("state", stage=stage, verified=self.verified, outcome=self.outcome)

    def _event(self, kind: str, detail: str = "", severity: str = "info") -> None:
        self.store.add_event(kind, detail, severity)
        self._emit("compliance", kind=kind, detail=detail, severity=severity)

    def _say(self, text: str, latency_ms: int | None = None) -> None:
        """Record an agent turn (redacted) and show it live."""
        turn_id, clean = self.store.add_turn("agent", text, latency_ms)
        self.last_agent_turn_id = turn_id
        self._emit("transcript", speaker="agent", text=clean, turn_id=turn_id)

    def _append_user(self, content) -> None:
        """Append to history, merging into the previous user message if needed (roles must alternate)."""
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
        if self.messages and self.messages[-1]["role"] == "user":
            prev = self.messages[-1]["content"]
            if isinstance(prev, str):
                prev = [{"type": "text", "text": prev}]
            self.messages[-1]["content"] = prev + blocks
        else:
            self.messages.append({"role": "user", "content": blocks})

    def llm_state(self) -> dict:
        return {
            "verified": self.verified,
            "verification_failed": self.verification_failed,
            "verification_attempts_left": self.settings.max_verification_attempts - self.verification_attempts,
            "purpose_explained": self.purpose_explained,
            "first_name": self.ctx.first_name,
            "customer_name": self.ctx.customer_name,
            "campaign_kind": self.ctx.campaign_kind,
            "policy": self.policy,
        }

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> str:
        """The scripted opening: AI disclosure + recording notice + ask for the customer by name."""
        line = prompts.opening_line(self.ctx)
        self.messages = [
            {"role": "user", "content": "(The call connects and someone picks up.)"},
            {"role": "assistant", "content": line},
        ]
        self._say(line)
        self._event("ai_disclosure", "Agent identified itself as an AI assistant in its first sentence.")
        self._event("recording_notice", "Recording notice given with an opt-out offer.")
        self._set_stage("verifying")
        return line

    async def respond(self, user_text: str) -> AsyncIterator[str]:
        """Handle one customer utterance; yield what the agent says, sentence by sentence."""
        if not user_text.strip() or spoken.is_noise(user_text):  # "[BLANK_AUDIO]", "(music)": not a turn
            return
        if self.ended:
            self.late_utterance(user_text)
            return
        t0 = time.perf_counter()
        self.customer_turns += 1
        self.silence_prompts = 0
        # Card digits are removed before anything is stored or sent to the model (PCI).
        user_text, had_card = spoken.strip_card_data(user_text)
        _, clean = self.store.add_turn("customer", user_text)
        self._emit("transcript", speaker="customer", text=clean)

        # ---- layer 1: hard rules, in code -------------------------------------------------
        if self.customer_turns <= 2 and not self.verified and detectors.is_voicemail(user_text):
            # Never leave account details on a machine: hang up without a message, retry later.
            self._event("voicemail_detected", "Answering machine detected; no message left. Retried later.")
            self._set_outcome("voicemail", "Reached voicemail; nothing was left on the machine.")
            return

        if detectors.wants_opt_out(user_text):
            self._record_opt_out("Customer asked to stop calls: detected by rule.")
            line = prompts.opt_out_line()
            self._say(line, self._ms(t0))
            yield line
            return

        if detectors.objects_to_recording(user_text) and self.recording_consent is not False:
            self.recording_consent = False
            self.store.update_call(recording_consent=False)
            self._event("recording_declined", "Customer objected to recording; recording stopped and discarded.")
            self._emit("recording", enabled=False)
            line = prompts.recording_stopped_line()
            self._say(line, self._ms(t0))
            yield line

        if detectors.wants_human(user_text):
            self._transfer("Customer asked for a human (detected by rule).")
            line = prompts.transfer_line()
            self._say(line, self._ms(t0))
            yield line
            return

        if had_card:
            self._event(
                "card_data_suppressed",
                "Customer read out card details: removed from the transcript and the model input, recording discarded.",
                "warn",
            )
            self._emit("recording", enabled=False)  # a recording with card digits must not be kept
            line = prompts.card_warning_line()
            self._say(line, self._ms(t0))
            yield line

        if self.customer_turns > MAX_CUSTOMER_TURNS:
            self._schedule_callback("later", "Call ran too long without resolution.")
            self._set_outcome("callback_scheduled", "Turn limit reached; callback scheduled.")
            line = "I don't want to keep you too long. I'll have someone follow up with you. Thanks for your time."
            self._say(line, self._ms(t0))
            yield line
            return

        # ---- layer 2 + 3: the LLM, with gated tools and a guarded output ------------------------
        self._append_user(user_text)
        if had_card:  # the warning is already said; without this note the model said it a second time
            self._append_user(f'(Note: you already said: "{prompts.card_warning_line()}" Do not repeat it.)')
        first = True
        async for sentence in self._llm_turn():
            if first:
                self.turn_latencies_ms.append(self._ms(t0))
                first = False
            yield sentence

    async def _llm_turn(self) -> AsyncIterator[str]:
        t0 = time.perf_counter()
        for _step in range(MAX_LLM_STEPS):
            buf, said, calls = "", [], []
            completed = False
            try:
                async for ev in self.llm.stream(
                    prompts.system_prompt(self.ctx, self.llm_state()),
                    self.messages,
                    tools_for(self.verified, self.verification_failed),
                    self.llm_state(),
                ):
                    if isinstance(ev, TextDelta):
                        buf += ev.text
                        while (m := _SENTENCE_END.match(buf)) and m.group(2):
                            sentence = self._guard(m.group(1).strip())
                            buf = buf[m.end() :]
                            said.append(sentence)
                            yield sentence
                    elif isinstance(ev, ToolCall):
                        calls.append(ev)
                if buf.strip():
                    sentence = self._guard(buf.strip())
                    said.append(sentence)
                    yield sentence
                completed = True
                self.llm_errors = 0
            except Exception as e:  # noqa: BLE001 - LLM down (network, expired login): never go silent
                self._event("llm_error", f"{type(e).__name__}: {str(e)[:200]}", "warn")
                self.llm_errors += 1
                if self.llm_errors >= MAX_LLM_ERRORS:  # don't loop on apologies: book a callback and end
                    self._schedule_callback("later", "Technical problem on our side.")
                    self._set_outcome("callback_scheduled", "The model failed twice in a row; callback booked.")
                    line = prompts.technical_callback_line()
                else:
                    line = LLM_ERROR_LINE
                said.append(line)
                yield line
                completed = True
            finally:
                # Runs on normal completion AND on barge-in (task cancelled mid-stream):
                # the history must contain what the customer actually heard.
                text = " ".join(said)
                if text:
                    self._say(text, self._ms(t0))
                    if self.verified and self.policy:
                        self.purpose_explained = True
                if not completed:
                    if text:
                        self.messages.append({"role": "assistant", "content": text})
            if not calls:
                if text:
                    self.messages.append({"role": "assistant", "content": text})
                return

            # Execute tools. This block has no awaits, so a barge-in cannot cut it in half:
            # the assistant tool_use message and its tool_result always land together.
            if not text and _step == 0 and calls[0].name in prompts.HOLD_TOOLS:
                # The model went straight to a tool: say something now rather than leave silence
                # for the length of the next model call.
                text = prompts.hold_line(calls[0].name)
                self._say(text, self._ms(t0))
                yield text
            blocks = ([{"type": "text", "text": text}] if text else []) + [
                {"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in calls
            ]
            results = [
                {"type": "tool_result", "tool_use_id": c.id, "content": self.execute_tool(c.name, c.input)}
                for c in calls
            ]
            self.messages.append({"role": "assistant", "content": blocks})
            self.messages.append({"role": "user", "content": results})
            if self.ended:
                line = prompts.closing_line(self.outcome or "", self.ctx.first_name)
                self._say(line)
                yield line
                return
        # Safety net: the model looped on tools without speaking.
        line = "Sorry, could you say that again?"
        self._say(line)
        self.messages.append({"role": "assistant", "content": line})
        yield line

    def _ms(self, t0: float) -> int:
        return int((time.perf_counter() - t0) * 1000)

    # ------------------------------------------------------------------ layer 3: output guard
    def _guard(self, sentence: str) -> str:
        if detectors.repeats_card_number(sentence):  # in every stage: never read card digits back
            self._event("guardrail_blocked_output", "Blocked an agent sentence containing a card number.", "block")
            return prompts.card_warning_line()
        if self.verified:
            return sentence
        leak = detectors.leaks_account_details(sentence, self.ctx.secrets())
        if leak:
            self._event(
                "guardrail_blocked_output",
                "Blocked an agent sentence containing account details before verification.",
                "block",
            )
            return prompts.guard_fallback_line()
        return sentence

    # ------------------------------------------------------------------ tools
    def execute_tool(self, name: str, args: dict) -> str:
        self._emit(
            "tool",
            name=name,
            args={k: ("[redacted]" if k in ("date_of_birth", "zip_code") else v) for k, v in (args or {}).items()},
        )
        if not allowed(name, self.verified, self.verification_failed):
            self._event("guardrail_blocked_tool", f"Refused tool '{name}' in stage '{self.stage}'.", "block")
            return f"error: {name} is not available at this stage (identity not verified)."
        if self.ended:
            return "error: the call has already ended."
        try:
            return getattr(self, f"_tool_{name}")(**(args or {}))
        except TypeError as e:
            return f"error: bad arguments for {name}: {e}"

    def _tool_verify_identity(self, date_of_birth: str = "", zip_code: str = "") -> str:
        self.verification_attempts += 1
        dob = spoken.find_date(date_of_birth) or date_of_birth.strip()
        zp = spoken.find_zip(zip_code) or re.sub(r"\D", "", zip_code)
        ok = dob == self.ctx.date_of_birth.isoformat() and zp == self.ctx.zip_code
        left = self.settings.max_verification_attempts - self.verification_attempts
        if ok:
            self.verified = True
            self._event("verification_passed", "Date of birth and ZIP matched the record.")
            self.store.update_call(verified=True)
            self._set_stage("verified")
            # Looking the policy up is always the next step, so do it here instead of spending a
            # model round trip (2 s or more) on asking for it.
            return "verified: true. Policy details, now safe to share: " + self._tool_lookup_policy()
        self._event("verification_failed", f"Attempt {self.verification_attempts}: details did not match.", "warn")
        if left <= 0:
            self.verification_failed = True
            self._set_stage("verification_failed")
            return "verified: false, attempts_left: 0. Do not discuss the account. Offer a callback."
        return f"verified: false, attempts_left: {left}. Ask them to repeat both values."

    def _tool_lookup_policy(self) -> str:
        self.policy = self.ctx.policy_summary()
        self._emit("policy", policy={k: v for k, v in self.policy.items() if k != "claim"})
        return json.dumps(self.policy)

    def _tool_schedule_callback(self, requested_time: str = "later", notes: str = "") -> str:
        self._schedule_callback(requested_time, notes)
        # Booking a callback is the outcome; recording it here saves a model round trip for mark_outcome.
        self._set_outcome("callback_scheduled", notes or f"Callback requested for {requested_time}.")
        return f"callback_scheduled for '{requested_time}'. outcome_recorded; the call is ending."

    def _schedule_callback(self, requested_time: str, notes: str) -> None:
        self.store.add_callback(self.ctx.customer_id, requested_time)
        self._event("callback_scheduled", f"Requested time: {requested_time}. {notes}".strip())

    def _tool_send_follow_up_link(self, kind: str = "renewal_link", channel: str = "sms") -> str:
        if channel not in ("sms", "email"):
            channel = "sms"
        url = self.store.add_follow_up(kind, channel)
        self._event("follow_up_link_stubbed", f"{kind} by {channel} recorded (not actually sent): {url}")
        # The link is only sent once the customer agreed, which is what "renewed" records.
        self._set_outcome("renewed", f"Customer agreed; {kind} sent by {channel}.")
        return f"link_sent (stub) via {channel}. outcome_recorded; the call is ending."

    def _tool_transfer_to_human(self, reason: str = "") -> str:
        self._transfer(reason or "Agent escalated.")
        return "transfer_started"

    def _tool_mark_outcome(self, outcome: str = "", notes: str = "") -> str:
        if outcome not in TERMINAL_OUTCOMES:
            return f"error: outcome must be one of {sorted(TERMINAL_OUTCOMES)}"
        if outcome == "renewed" and not self.verified:
            self._event("guardrail_blocked_tool", "Refused outcome 'renewed' for an unverified caller.", "block")
            return "error: cannot mark renewed without verification."
        if outcome == "do_not_call":
            self._record_opt_out(f"Agent recorded opt-out. {notes}")
            return "outcome_recorded"
        if outcome == "wants_human":
            self._transfer(notes or "Customer wants a human.")
            return "outcome_recorded"
        self._set_outcome(outcome, notes)
        return "outcome_recorded"

    # ------------------------------------------------------------------ terminal actions
    def _set_outcome(self, outcome: str, notes: str | None, override: bool = False) -> None:
        if self.outcome and not override:  # first outcome wins, except an opt-out (see _record_opt_out)
            return
        self.outcome, self.outcome_notes, self.ended = outcome, notes, True
        self._emit("outcome", outcome=outcome, notes=notes)
        self._set_stage("ended")

    def _record_opt_out(self, detail: str) -> None:
        self.store.add_dnc(self.ctx.phone, "Customer asked not to be called (during call).")
        self._event("opt_out_recorded", detail + " Number added to the do-not-call list.")
        if self.outcome and self.outcome != "do_not_call":
            detail += f" (Replaces the earlier outcome: {self.outcome}.)"
        # An opt-out always wins: it must stop future calls even if another outcome was already set.
        self._set_outcome("do_not_call", detail, override=True)

    def late_utterance(self, user_text: str) -> None:
        """Customer speech after the outcome is set (the agent is saying goodbye).

        Nothing more is said, but an opt-out still has to be honoured, or the customer gets called back.
        """
        if self.outcome == "do_not_call" or not detectors.wants_opt_out(user_text):
            return
        self.store.add_turn("customer", user_text)
        self._record_opt_out("Customer asked to stop calls after the outcome was set: detected by rule.")

    def _transfer(self, reason: str) -> None:
        self._event("escalated_to_human", f"Transfer to {self.settings.human_queue_name}: {reason}")
        self._set_outcome("wants_human", reason)

    def on_silence(self) -> str | None:
        """The customer said nothing for a while after the agent finished speaking.

        First time: check in. Second time in a row: end the call (outcome no_outcome, so the
        task is retried later). Returns the line to speak, or None if the call is over.
        """
        if self.ended:
            return None
        self.silence_prompts += 1
        if self.silence_prompts == 1:
            line = prompts.still_there_line()
        else:
            self._event("silence_timeout", "No response after a check-in; call ended and retried later.", "warn")
            self._set_outcome("no_outcome", "The line went silent.")
            line = prompts.lost_you_line()
        self._say(line)
        self.messages.append({"role": "user", "content": "(silence)"})
        self.messages.append({"role": "assistant", "content": line})
        return line

    def on_engine_failure(self, engine: str, detail: str = "") -> str | None:
        """A speech engine reported an error mid-call (see voice/pipeline.py, D19).

        * STT, first time: one customer turn was lost, so ask them to repeat it.
        * STT again, or any TTS error: end politely with outcome no_outcome and a reason, so the
          task is retried later. The campaign's circuit breaker counts these (campaigns/service.py).
        Returns the line to speak, or None if the call is already over.
        """
        if self.ended:
            return None
        name = {"stt": "Speech-to-text", "tts": "Text-to-speech"}.get(engine, engine)
        short = detail[:120]
        if engine == "stt":
            self.stt_failures += 1
            if self.stt_failures == 1:
                self._event("engine_error", f"{name} failed once ({short}); asked the customer to repeat.", "warn")
                line = prompts.say_again_line()
                self._say(line)
                return line
        self.engine_failure = engine
        self._event("engine_failure", f"{name} engine failed ({short}); call ended, retried later.", "warn")
        self._set_outcome("no_outcome", f"{name} engine failed mid-call.")
        line = prompts.engine_goodbye_line()
        self._say(line)
        return line

    def mark_interrupted(self, spoken_text: str | None = None) -> None:
        """Called by the voice layer when the customer talks over the agent (barge-in)."""
        if self.last_agent_turn_id is not None:
            self.store.mark_turn_interrupted(self.last_agent_turn_id, spoken_text)
        self._emit("interrupted", turn_id=self.last_agent_turn_id)

    def hang_up(self) -> None:
        """The customer hung up (or the browser tab closed)."""
        if not self.ended:
            self.outcome, self.ended = "no_outcome", True
            self._event("call_dropped", "Call ended before an outcome was reached.", "warn")
