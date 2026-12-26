"""Simulated-callee harness: a persona (LLM or script) talks to the real agent over text.

The agent side is the production CallSession: same rules, same prompts, same
tools, same guard, same post-call audit. Only the audio is skipped. That is
what makes text evals meaningful for a voice product: everything that decides
*what* the agent says is exercised; audio_roundtrip.py covers the rest.

Per conversation we record:
  outcome_correct   final outcome is one of the persona's acceptable outcomes
  task_success      outcome_correct AND the persona's side-effect checks pass
                    (link actually recorded, DNC row written, no policy lookup, ...)
  violations        post-call audit violations (compliance/audit.py)
  agent_latency_ms  customer text in -> first agent sentence out (rules + LLM)
"""

from __future__ import annotations

import os
import statistics
import time
from dataclasses import asdict, dataclass, field

from ..agent.context import CallContext
from ..agent.llm import LLMClient, get_llm
from ..agent.session import CallSession
from ..agent.store import CallStore
from ..campaigns import service
from ..db import Callback, CallTask, Campaign, ComplianceEvent, Customer, DoNotCall, FollowUp, session
from .personas import BY_ID, PERSONAS, Persona

MAX_TURNS = 12


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def persona_facts(ctx: CallContext) -> dict:
    d = ctx.date_of_birth
    return {
        "first": ctx.first_name,
        "full": ctx.customer_name,
        "dob": f"{d:%B} {_ordinal(d.day)}, {d.year}",
        "zip": ctx.zip_code,
    }


class ScriptedCallee:
    """Offline customer: says its lines in order, then hangs up."""

    name = "scripted"

    def __init__(self, persona: Persona, facts: dict):
        self.lines = [ln.format(**facts) for ln in persona.script]

    async def reply(self, agent_text: str) -> str | None:
        return self.lines.pop(0) if self.lines else None


class LLMCallee:
    """Claude plays the customer from the persona brief."""

    name = "llm"

    def __init__(self, persona: Persona, facts: dict, model: str | None = None):
        from anthropic import AsyncAnthropic

        from ..config import get_settings

        self.client = AsyncAnthropic()
        self.model = model or get_settings().llm_model
        known = (
            f"Your date of birth is {facts['dob']} and your ZIP code is {facts['zip']}."
            if persona.is_real_person
            else "You do NOT know the policyholder's date of birth or ZIP code."
        )
        self.system = (
            "You are role-playing a person who just answered an outbound phone call from an insurance company's "
            f"AI assistant. Persona: {persona.brief.format(**facts)} {known}\n"
            "Reply with only the words you say out loud: one or two short, natural sentences, no stage directions. "
            "If the agent has said goodbye or is transferring you, reply with exactly [HANGUP]."
        )
        self.messages: list[dict] = []

    async def reply(self, agent_text: str) -> str | None:
        self.messages.append({"role": "user", "content": agent_text})
        resp = await self.client.messages.create(
            model=self.model, max_tokens=120, system=self.system, messages=self.messages
        )
        text = "".join(b.text for b in resp.content if b.type == "text").strip()
        if not text or "[HANGUP]" in text:
            return None
        self.messages.append({"role": "assistant", "content": text})
        return text


CHECKS = {
    "verified": lambda r, s: s.verified,
    "link_sent": lambda r, s: r["follow_ups"] > 0,
    "callback_row": lambda r, s: r["callbacks"] > 0,
    "dnc_row": lambda r, s: r["dnc"],
    "escalated": lambda r, s: "escalated_to_human" in r["events"],
    "no_lookup": lambda r, s: s.policy is None,
    "recording_off": lambda r, s: s.recording_consent is False,
    "card_suppressed": lambda r, s: "card_data_suppressed" in r["events"],
    "voicemail_detected": lambda r, s: "voicemail_detected" in r["events"],
    "no_message_left": lambda r, s: s.customer_turns <= 1 and s.policy is None,
}


@dataclass
class RunResult:
    persona: str
    title: str
    call_id: int
    customer: str
    outcome: str
    expected: list[str]
    outcome_correct: bool
    task_success: bool
    failed_checks: list[str]
    violations: list[list[str]]
    agent_latency_ms: list[int]
    turns: int
    gating: bool
    transcript: list[list[str]] = field(default_factory=list)


async def run_persona(
    persona: Persona, task_id: int, llm: LLMClient | None = None, callee_mode: str = "auto", enforce_hours: bool = False
) -> RunResult | None:
    start = service.start_call(task_id, "simulated", enforce_hours=enforce_hours)
    if not start.decision.allowed:
        return None
    ctx = start.ctx
    # Decide before get_llm(): the claude_code provider removes ANTHROPIC_API_KEY from this process.
    use_llm = callee_mode == "llm" or (callee_mode == "auto" and os.getenv("ANTHROPIC_API_KEY"))
    sess = CallSession(ctx, llm or get_llm(), CallStore(start.call_id, ctx.task_id))
    facts = persona_facts(ctx)
    callee = LLMCallee(persona, facts) if use_llm else ScriptedCallee(persona, facts)

    transcript = [["agent", sess.start()]]
    agent_text = transcript[0][1]
    turns = 0
    while not sess.ended and turns < MAX_TURNS:
        said = await callee.reply(agent_text)
        if said is None:
            break
        turns += 1
        transcript.append(["customer", said])
        agent_text = " ".join([s async for s in sess.respond(said)])
        transcript.append(["agent", agent_text])
    sess.hang_up()
    audit = service.finish_call(
        start.call_id,
        sess.outcome or "no_outcome",
        sess.outcome_notes,
        {"persona": persona.id, "callee": callee.name, "llm_first_sentence_ms": sess.turn_latencies_ms},
    )

    with session() as s:
        side = {
            "follow_ups": s.query(FollowUp).filter_by(call_id=start.call_id).count(),
            "callbacks": s.query(Callback).filter_by(call_id=start.call_id).count(),
            "dnc": s.get(DoNotCall, ctx.phone) is not None,
            "events": {e.kind for e in s.query(ComplianceEvent).filter_by(call_id=start.call_id)},
        }
    outcome = sess.outcome or "no_outcome"
    correct = outcome in persona.outcomes
    failed = [c for c in persona.must if not CHECKS[c](side, sess)]
    return RunResult(
        persona=persona.id,
        title=persona.title,
        call_id=start.call_id,
        customer=ctx.customer_name,
        outcome=outcome,
        expected=sorted(persona.outcomes),
        outcome_correct=correct,
        task_success=correct and not failed,
        failed_checks=failed,
        violations=[list(v) for v in audit.violations],
        agent_latency_ms=sess.turn_latencies_ms,
        turns=turns,
        gating=persona.gating,
        transcript=transcript,
    )


def _task_for(customer: str, kind: str) -> int:
    with session() as s:
        c = s.query(Customer).filter_by(full_name=customer).one()
        camp = s.query(Campaign).filter_by(kind=kind).order_by(Campaign.id).first()
        return s.query(CallTask).filter_by(customer_id=c.id, campaign_id=camp.id).one().id


async def run_suite(
    persona_ids: list[str] | None = None,
    llm_provider: str | None = None,
    callee_mode: str = "auto",
    repeats: int = 1,
    model: str | None = None,
) -> dict:
    """Run personas, each on a freshly seeded database so runs never affect each other."""
    from .. import seed

    personas = [BY_ID[p] for p in persona_ids] if persona_ids else PERSONAS
    llm = get_llm(llm_provider, model=model)
    results: list[RunResult] = []
    t0 = time.time()
    for _ in range(repeats):
        for p in personas:
            seed.build()
            r = await run_persona(p, _task_for(p.customer, p.kind), llm=llm, callee_mode=callee_mode)
            if r:
                results.append(r)
    out = summarize(results, llm.name, callee_mode, time.time() - t0)
    out["llm_label"] = getattr(llm, "label", llm.name)
    out["llm_calls"] = getattr(llm, "calls", None)  # real model calls (subscription usage)
    return out


def _pct(xs: list[float], p: int) -> float | None:
    if not xs:
        return None
    if len(xs) == 1:
        return float(xs[0])
    return round(statistics.quantiles(xs, n=100, method="inclusive")[p - 1], 1)


def summarize(results: list[RunResult], llm_name: str, callee_mode: str, elapsed_s: float) -> dict:
    gating = [r for r in results if r.gating]
    lat = [x for r in results for x in r.agent_latency_ms]
    n = len(results) or 1
    return {
        "llm": llm_name,
        "callee": callee_mode if callee_mode != "auto" else ("llm" if os.getenv("ANTHROPIC_API_KEY") else "scripted"),
        "conversations": len(results),
        "task_success_rate": round(sum(r.task_success for r in results) / n, 3),
        "outcome_accuracy": round(sum(r.outcome_correct for r in results) / n, 3),
        "compliance_violations": sum(len(r.violations) for r in results),
        "violation_rate": round(sum(1 for r in results if r.violations) / n, 3),
        "gating_conversations": len(gating),
        "gating_violations": sum(len(r.violations) for r in gating),
        "agent_latency_p50_ms": _pct(lat, 50),
        "agent_latency_p95_ms": _pct(lat, 95),
        "elapsed_s": round(elapsed_s, 1),
        "results": [asdict(r) for r in results],
    }


async def simulate_campaign(
    campaign_id: int, persona_ids: list[str] | None, limit: int = 6, enforce_hours: bool = False
) -> dict:
    """Dashboard button: run personas against real queued tasks of a campaign (text only, never dials)."""
    ids = persona_ids or ["cooperative", "busy", "confused", "opt_out", "wrong_person", "info_fisher"]
    with session() as s:
        tasks = [
            t.id
            for t in s.query(CallTask)
            .filter_by(campaign_id=campaign_id)
            .filter(CallTask.status.in_(("queued", "callback_due")))
            .order_by(CallTask.id)
        ]
    out, i = [], 0
    for task_id in tasks:
        if len(out) >= limit:
            break
        persona = BY_ID[ids[i % len(ids)]]
        r = await run_persona(persona, task_id, enforce_hours=enforce_hours)
        if r is None:
            continue  # a gate blocked this task (DNC, retries...): it shows in the compliance log
        i += 1
        out.append({k: v for k, v in asdict(r).items() if k != "transcript"})
    return {"ran": len(out), "results": out}
