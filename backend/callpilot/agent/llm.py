"""LLM clients behind one tiny interface, so the agent never knows which one it has.

    async for event in llm.stream(system, messages, tools, state):
        TextDelta(text)        -> speak it (after the output guard)
        ToolCall(id, name, input)
        Done(stop_reason)

Implementations:

* ``AnthropicLLM`` - Claude over the streaming Messages API. Text deltas are
  yielded as they arrive, which is what makes time-to-first-audio low: the
  TTS starts on the first sentence while Claude is still writing the second.
* ``FakeLLM`` - a deterministic, rule-based dialogue policy. It is not a toy
  chatbot: it follows the same tool protocol as Claude, so every test, the
  eval harness and the browser demo run offline and give repeatable results.
  It reads the ``state`` dict (Claude ignores it; Claude gets the same facts
  through the system prompt).

* ``ClaudeCodeLLM`` (``claude_code.py``) - Claude through your own Claude Code
  login, via the Agent SDK or the ``claude -p`` CLI. For local testing without an API key.

``get_llm()`` picks one from settings (LLM_PROVIDER=auto|claude_code|anthropic|fake).
"""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Protocol

from ..config import get_settings
from . import spoken


@dataclass
class TextDelta:
    text: str


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict = field(default_factory=dict)


@dataclass
class Done:
    stop_reason: str = "end_turn"


LLMEvent = TextDelta | ToolCall | Done


class LLMClient(Protocol):
    name: str

    def stream(self, system: str, messages: list[dict], tools: list[dict], state: dict) -> AsyncIterator[LLMEvent]: ...


# ---------------------------------------------------------------------------
# Claude
# ---------------------------------------------------------------------------


class AnthropicLLM:
    name = "anthropic"

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        max_tokens: int | None = None,
        timeout_s: float | None = None,
    ):
        from anthropic import AsyncAnthropic

        s = get_settings()
        self.model = model or s.llm_model
        self.max_tokens = max_tokens or s.llm_max_tokens
        self.client = AsyncAnthropic(
            api_key=api_key or s.anthropic_api_key or os.getenv("ANTHROPIC_API_KEY"),
            timeout=timeout_s or s.llm_timeout_s,
        )

    async def stream(self, system, messages, tools, state) -> AsyncIterator[LLMEvent]:
        kwargs = dict(
            model=self.model,
            max_tokens=self.max_tokens,
            # The system prompt is mostly static per call state, so cache it:
            # cheaper and a little faster on every turn after the first.
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=messages,
        )
        if tools:
            kwargs["tools"] = tools
        async with self.client.messages.stream(**kwargs) as stream:
            async for text in stream.text_stream:
                yield TextDelta(text)
            final = await stream.get_final_message()
        for block in final.content:
            if block.type == "tool_use":
                yield ToolCall(block.id, block.name, dict(block.input))
        yield Done(final.stop_reason or "end_turn")


# ---------------------------------------------------------------------------
# Fake (offline, deterministic)
# ---------------------------------------------------------------------------

_YES = re.compile(
    r"\b(yes|yeah|yep|yup|speaking|this is (she|he|him|her|me|they)|that'?s me|it'?s me|sure|correct|"
    r"go ahead|sounds good|okay|ok|please do|do it|absolutely|definitely|i will|i'll)\b",
    re.IGNORECASE,
)
_NO_PERSON = re.compile(
    r"\b(wrong (number|person)|no one (here )?by that name|nobody (here )?by that name|"
    r"(doesn'?t|does not) live here|you have the wrong|not (him|her|me)|there'?s no \w+ here|"
    r"i'?m not \w+|this isn'?t \w+|never heard of)\b",
    re.IGNORECASE,
)
_BUSY = re.compile(
    r"\b(busy|bad time|not a good time|call (me )?(back|later)|later|tomorrow|driving|in a meeting|"
    r"can'?t talk|another time|next week|monday|tuesday|wednesday|thursday|friday|evening|morning|"
    r"afternoon)\b",
    re.IGNORECASE,
)
_AGREE = re.compile(
    r"\b(renew|go ahead|sounds good|send (it|me|the link)|i'?ll (pay|upload|do it|take care)|"
    r"yes,? please|please send|text me|email me|that works|let'?s do it|i want to)\b",
    re.IGNORECASE,
)
_WHAT = re.compile(
    r"\b(what('?s| is) (this|it) about|who is this|what do you want|why are you calling|what\?|huh|"
    r"i don'?t understand|confused|what do you mean|sorry\?|say that again|repeat)\b",
    re.IGNORECASE,
)
_ANGRY = re.compile(
    r"\b(ridiculous|annoying|stupid|scam|hate|sick of|fed up|waste of|angry|leave me alone|"
    r"how dare|unacceptable|furious)\b",
    re.IGNORECASE,
)
_DECLINE = re.compile(
    r"\b(no thanks|not interested|no,? thank you|i'?ll pass|don'?t want to renew|cancel)\b", re.IGNORECASE
)
_DISPUTE = re.compile(
    r"\b(already paid|i paid (that|it|this)|that'?s (wrong|not right|too much|incorrect)|dispute|overcharg\w*|"
    r"(amount|bill|charge) is (wrong|incorrect)|never (got|received) (a|the) bill)\b",
    re.IGNORECASE,
)
_THIRD_PARTY = re.compile(
    r"\b(this is (his|her|their) (son|daughter|wife|husband|partner|mom|mother|dad|father|kid|child)|"
    r"(he|she|they)'?s? (is |are )?not (home|here|in|available)|(mom|mum|dad|my (mom|dad|wife|husband))'?s? "
    r"(is )?not (home|here|in)|can i take a message)\b",
    re.IGNORECASE,
)
_TIME_HINT = re.compile(
    r"\b((tomorrow|today|tonight|next week|monday|tuesday|wednesday|thursday|friday|saturday|"
    r"sunday)( (morning|afternoon|evening|night))?( (at|around|after|before) \d{1,2}(:\d\d)? ?(am|pm)?)?|"
    r"(at|around|after|before) \d{1,2}(:\d\d)? ?(am|pm)?|in an hour|in (two|2|a couple of) hours|"
    r"this (afternoon|evening))\b",
    re.IGNORECASE,
)


def _tool_names(tools: list[dict]) -> set[str]:
    return {t["name"] for t in tools}


def _last_user_text(messages: list[dict]) -> str:
    for m in reversed(messages):
        if m["role"] != "user":
            continue
        if isinstance(m["content"], str):
            return m["content"]
        texts = [b.get("text", "") for b in m["content"] if b.get("type") == "text"]
        if texts:
            return " ".join(texts)
    return ""


def _pending_tool_results(messages: list[dict]) -> list[dict]:
    """Tool results in the last user message, if the last message is one."""
    if not messages or messages[-1]["role"] != "user" or isinstance(messages[-1]["content"], str):
        return []
    return [b for b in messages[-1]["content"] if b.get("type") == "tool_result"]


class FakeLLM:
    """Rule-based stand-in for Claude. Reads ``state`` keys set by CallSession:

    verified, verification_failed, purpose_explained, first_name, campaign_kind,
    policy (dict, only once verified), awaiting (what we asked for last).
    """

    name = "fake"

    def __init__(self, delay_s: float = 0.0):
        self.delay_s = delay_s  # simulate token streaming latency if you want realistic timing
        self._n = 0

    def _id(self) -> str:
        self._n += 1
        return f"toolu_fake_{self._n}"

    async def stream(self, system, messages, tools, state) -> AsyncIterator[LLMEvent]:
        text, calls = self._decide(messages, tools, state)
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        for chunk in re.findall(r"\S+\s*", text):  # stream word by word, like real token deltas
            yield TextDelta(chunk)
            if self.delay_s:
                await asyncio.sleep(self.delay_s / 10)
        for name, args in calls:
            yield ToolCall(self._id(), name, args)
        yield Done("tool_use" if calls else "end_turn")

    # The policy. Returns (text_to_say, [(tool, args), ...]).
    def _decide(self, messages, tools, state) -> tuple[str, list[tuple[str, dict]]]:
        names = _tool_names(tools)
        results = _pending_tool_results(messages)
        user = _last_user_text(messages)
        first = state.get("first_name", "there")

        # 1) React to tool results we asked for on the previous step.
        if results:
            if any("verified: true" in str(r.get("content", "")) for r in results) and not state.get("policy"):
                return "", [("lookup_policy", {})]  # verified: fetch the facts before speaking
            return self._after_tools(results, state), []

        # 2) Before verification: confirm identity, collect DOB + ZIP.
        if not state.get("verified"):
            if _THIRD_PARTY.search(user) and "schedule_callback" in names:
                t = _TIME_HINT.search(user)
                return (
                    "No problem, I'll try again another time.",
                    [
                        (
                            "schedule_callback",
                            {"requested_time": t.group(0) if t else "later", "notes": "Someone else answered."},
                        )
                    ],
                )
            if _NO_PERSON.search(user):
                return (
                    "I'm sorry for the trouble. I'll update our records. Have a good day.",
                    [("mark_outcome", {"outcome": "wrong_person", "notes": "Callee said wrong person."})],
                )
            if state.get("verification_failed"):
                if _BUSY.search(user) or _YES.search(user):
                    t = _TIME_HINT.search(user)
                    return (
                        "",
                        [
                            (
                                "schedule_callback",
                                {
                                    "requested_time": t.group(0) if t else "a better time",
                                    "notes": "Could not verify; customer to call back.",
                                },
                            ),
                            (
                                "mark_outcome",
                                {"outcome": "callback_scheduled", "notes": "Verification failed; callback arranged."},
                            ),
                        ],
                    )
                return (
                    "Since I couldn't verify your identity, I can't go into details. "
                    "I can have a colleague call you, or you can call us at the number on your policy documents. "
                    "Would a callback work?",
                    [],
                )
            dob = spoken.find_date(user)
            zip_code = spoken.find_zip(user)
            if "verify_identity" in names and dob and zip_code:
                return ("Thank you, one moment.", [("verify_identity", {"date_of_birth": dob, "zip_code": zip_code})])
            if dob and not zip_code:
                return ("Thanks. And the ZIP code on your policy?", [])
            if zip_code and not dob:
                return ("Thanks. And your date of birth?", [])
            if _ANGRY.search(user):
                return (
                    f"I'm sorry to bother you, {first}. This will only take a minute, or I can call back "
                    "at a better time. If you'd like to continue, could you confirm your date of birth and ZIP code?",
                    [],
                )
            if _BUSY.search(user):
                t = _TIME_HINT.search(user)
                return (
                    "No problem.",
                    [
                        (
                            "schedule_callback",
                            {"requested_time": t.group(0) if t else "later today", "notes": "Busy at first contact."},
                        ),
                        (
                            "mark_outcome",
                            {"outcome": "callback_scheduled", "notes": "Customer busy; asked for a callback."},
                        ),
                    ],
                )
            if _WHAT.search(user):
                return (
                    "I'm calling from your insurance company about your account. Before I can share any "
                    "details I need to confirm I'm speaking with the right person. Could you tell me your "
                    "date of birth and the ZIP code on your policy?",
                    [],
                )
            if _YES.search(user):
                return (
                    f"Thanks, {first}. Before we go on, to protect your privacy, could you please confirm "
                    "your date of birth and the ZIP code on your policy?",
                    [],
                )
            return (
                "Sorry, I didn't catch that. Am I speaking with "
                + state.get("customer_name", "the policyholder")
                + "? If so, please confirm your date of birth and ZIP code.",
                [],
            )

        # 3) Verified. First get the facts, then explain why we called.
        if not state.get("policy"):
            return ("", [("lookup_policy", {})])
        if not state.get("purpose_explained"):
            return self._purpose(state), []

        if _ANGRY.search(user) and not _AGREE.search(user):
            return (
                "I understand, and I'm sorry for the frustration. I can connect you with a member of our "
                "team, or schedule a callback at a time that suits you. Which would you prefer?",
                [],
            )
        if _DISPUTE.search(user):
            return (
                "I understand. Let me get someone from billing who can look into that with you.",
                [("transfer_to_human", {"reason": "Billing dispute: customer questions the amount."})],
            )
        if _DECLINE.search(user):
            return (
                "Understood.",
                [("mark_outcome", {"outcome": "declined", "notes": "Customer declined on the call."})],
            )
        if _BUSY.search(user) and not _AGREE.search(user):
            t = _TIME_HINT.search(user)
            return (
                "",
                [
                    (
                        "schedule_callback",
                        {"requested_time": t.group(0) if t else "later", "notes": "Asked to call back."},
                    ),
                    ("mark_outcome", {"outcome": "callback_scheduled", "notes": "Customer asked for a callback."}),
                ],
            )
        if _AGREE.search(user) or _YES.search(user):
            kind = {
                "renewal_reminder": "renewal_link",
                "missing_documents": "upload_link",
                "premium_due": "payment_link",
            }[state.get("campaign_kind", "renewal_reminder")]
            channel = "email" if re.search(r"\bemail\b", user, re.IGNORECASE) else "sms"
            return (
                "",
                [
                    ("send_follow_up_link", {"kind": kind, "channel": channel}),
                    ("mark_outcome", {"outcome": "renewed", "notes": f"Customer agreed; {kind} sent by {channel}."}),
                ],
            )
        if _WHAT.search(user):
            return self._purpose(state), []
        return ("Would you like me to text you a secure link to take care of it, or would another time be better?", [])

    def _purpose(self, state) -> str:
        p = state["policy"]
        kind = state.get("campaign_kind")
        if kind == "missing_documents" and p.get("claim"):
            docs = " and ".join(p["claim"]["missing_documents"])
            return (
                f"Thanks for confirming. I'm calling about your claim for {p['claim']['description'].lower()}. "
                f"To keep it moving we still need the {docs}. I can text you a secure upload link. Shall I send it?"
            )
        if kind == "premium_due" and p.get("amount_due"):
            return (
                f"Thanks for confirming. This is a reminder that a payment of {p['amount_due']} on your "
                f"{p['line']} policy is due on {p['due_date']}. I can text you a secure payment link. Would that help?"
            )
        return (
            f"Thanks for confirming. Your {p['line']} policy is up for renewal on {p['renewal_date']}, at "
            f"{p['annual_premium']} a year. I can text you a secure link to renew in a couple of minutes. Shall I send it?"
        )

    def _after_tools(self, results: list[dict], state) -> str:
        text = " ".join(str(r.get("content", "")) for r in results)
        if "verified: false" in text:
            if "attempts_left: 0" in text:
                return (
                    "I'm sorry, I wasn't able to verify those details, so I can't discuss the account. "
                    "Would you like a colleague to call you back, or you can reach us at the number on your policy documents."
                )
            return "Hmm, that doesn't match what I have. Could you repeat your date of birth and ZIP code?"
        if "policy_number" in text:
            return self._purpose(state)
        if "outcome_recorded" in text or "link_sent" in text or "callback_scheduled" in text:
            return ""  # closing line is scripted by CallSession
        if "transfer_started" in text:
            return ""
        return "Okay."


def get_llm(provider: str | None = None, model: str | None = None) -> LLMClient:
    p = provider or get_settings().resolved_llm_provider
    if p == "anthropic":
        return AnthropicLLM(model=model)
    if p == "claude_code":
        from .claude_code import ClaudeCodeLLM

        return ClaudeCodeLLM(model=model)
    if p == "fake":
        return FakeLLM()
    raise ValueError(f"Unknown LLM_PROVIDER {p!r}")
