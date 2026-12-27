"""Campaigns and the call queue.

A campaign is a list of customers to reach for one reason. Creating one
selects eligible policies from the book of business and queues a CallTask
for each. ``start_call`` is the single entry point for *every* call attempt,
whatever the channel, so the pre-call compliance gates can never be skipped:

    next_task() -> start_call() -> [gates] -> Call row + CallContext
                                          \\-> blocked: ComplianceEvent, no call
    ... conversation ...
    finish_call() -> outcome on Call + CallTask, post-call audit
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..agent.context import CallContext
from ..compliance.gates import GateDecision, check_can_call
from ..db import Call, CallTask, Campaign, Claim, ComplianceEvent, Policy, session, utcnow

KINDS = ("renewal_reminder", "missing_documents", "premium_due")
OPEN_STATUSES = ("queued", "in_progress", "callback_due")


def eligible_policies(s: Session, kind: str, today: date | None = None) -> list[tuple[Policy, Claim | None]]:
    today = today or date.today()
    if kind == "renewal_reminder":
        rows = s.scalars(
            select(Policy).where(Policy.status == "pending_renewal", Policy.renewal_date <= today + timedelta(days=45))
        ).all()
        return [(p, None) for p in rows]
    if kind == "premium_due":
        rows = s.scalars(select(Policy).where(Policy.amount_due_cents > 0)).all()
        return [(p, None) for p in rows]
    if kind == "missing_documents":
        rows = s.scalars(select(Claim).where(Claim.status == "awaiting_documents")).all()
        return [(c.policy, c) for c in rows]
    raise ValueError(f"unknown campaign kind {kind!r}")


def create_campaign(s: Session, name: str, kind: str) -> Campaign:
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    camp = Campaign(name=name, kind=kind, status="draft")
    s.add(camp)
    s.flush()
    # Not queued again: a policy with an open task of this kind (another campaign), or one whose task of this
    # kind finished recently (they renewed, declined, disputed it with a person...). See DECISIONS.md D15.
    from ..config import get_settings

    since = utcnow() - timedelta(days=get_settings().recontact_days)
    same_kind = select(CallTask.policy_id).join(Campaign).where(Campaign.kind == kind, Campaign.id != camp.id)
    open_ids = set(s.scalars(same_kind.where(CallTask.status.in_(OPEN_STATUSES))))
    open_ids |= set(s.scalars(same_kind.where(CallTask.status == "completed", CallTask.last_attempt_at > since)))
    for policy, claim in eligible_policies(s, kind):
        if policy.id in open_ids:
            continue
        s.add(
            CallTask(
                campaign_id=camp.id,
                customer_id=policy.customer_id,
                policy_id=policy.id,
                claim_id=claim.id if claim else None,
            )
        )
    s.flush()
    return camp


@dataclass
class StartResult:
    decision: GateDecision
    call_id: int | None = None
    ctx: CallContext | None = None


def start_call(task_id: int, channel: str, *, enforce_hours: bool = True, now: datetime | None = None) -> StartResult:
    """Run the gates; if they pass, create the Call row and return its context."""
    with session() as s:
        task = s.get(CallTask, task_id)
        if task is None:
            raise LookupError(f"task {task_id} not found")
        decision = check_can_call(s, task, now_utc=now, enforce_hours=enforce_hours)
        if not decision.allowed:
            s.add(
                ComplianceEvent(
                    task_id=task.id, kind=f"blocked_{decision.rule}", severity="block", detail=decision.reason
                )
            )
            if decision.rule in ("dnc", "retry_limit"):
                task.status = "blocked" if decision.rule == "dnc" else "exhausted"
                task.blocked_reason = decision.reason
            return StartResult(decision)
        # Claim the attempt atomically: two tabs (or a double click) can pass the gate at the same
        # moment, but only one UPDATE matches the attempt count both of them read.
        claimed = s.execute(
            update(CallTask)
            .where(CallTask.id == task.id, CallTask.attempts == task.attempts)
            .values(attempts=task.attempts + 1, last_attempt_at=now or utcnow(), status="in_progress")
            .execution_options(synchronize_session=False)
        ).rowcount
        if claimed != 1:
            busy = GateDecision(False, "busy", "Another call for this task started at the same moment.")
            s.add(ComplianceEvent(task_id=task.id, kind="blocked_busy", severity="block", detail=busy.reason))
            return StartResult(busy)
        s.refresh(task)
        call = Call(task_id=task.id, channel=channel, recording_consent=None)
        s.add(call)
        s.flush()
        hours_note = "" if enforce_hours else " Calling-hours check skipped (local demo/simulation, no real phone)."
        s.add(
            ComplianceEvent(
                call_id=call.id, task_id=task.id, kind="precall_checks_passed", detail=decision.reason + hours_note
            )
        )
        ctx = CallContext.from_task(s, task, call.id)
        return StartResult(decision, call.id, ctx)


def finish_call(call_id: int, outcome: str, notes: str | None, metrics: dict | None = None):
    """Close the Call, move the task forward, and run the post-call audit."""
    from ..compliance.audit import audit_call  # avoid import cycle

    with session() as s:
        call = s.get(Call, call_id)
        call.ended_at = call.ended_at or utcnow()
        call.outcome = outcome
        call.outcome_notes = notes
        call.state = "ended"
        if metrics:
            call.metrics = {**(call.metrics or {}), **metrics}
        task = call.task
        task.outcome = outcome
        if outcome in ("renewed", "declined", "wrong_person", "wants_human"):
            task.status = "completed"
        elif outcome == "do_not_call":
            task.status = "blocked"
            task.blocked_reason = "Customer opted out on the call."
        elif outcome == "callback_scheduled":
            task.status = "callback_due"
        # voicemail / no_outcome (dropped, silent line): retry later if attempts remain
        else:  # dropped / no outcome: retry later if attempts remain
            from ..config import get_settings

            task.status = "queued" if task.attempts < get_settings().max_attempts_per_task else "exhausted"
        if (metrics or {}).get("engine_failure"):
            _maybe_trip_breaker(s, task)
    return audit_call(call_id)


def _maybe_trip_breaker(s: Session, task: CallTask) -> None:
    """Circuit breaker: N calls in a row in this campaign ended in a speech-engine failure -> pause it.

    A broken STT/TTS fails every call the same way, and each failed call still rings a real person
    and spends one of their attempts. Pausing stops the dialler until someone fixes the engine and
    resumes the campaign (POST /api/campaigns/{id}/status). See DECISIONS.md D19.
    """
    from ..config import get_settings

    n = get_settings().engine_failures_to_pause
    camp = task.campaign
    if n <= 0 or camp is None or camp.status not in ("running", "draft"):
        return
    s.flush()
    recent = s.scalars(
        select(Call)
        .join(CallTask, Call.task_id == CallTask.id)
        .where(CallTask.campaign_id == camp.id, Call.ended_at.is_not(None))
        .order_by(Call.id.desc())
        .limit(n)
    ).all()
    failed = [(c.metrics or {}).get("engine_failure") for c in recent]
    if len(recent) == n and all(failed):
        camp.status = "paused"
        s.add(
            ComplianceEvent(
                task_id=task.id,
                kind="campaign_paused_engine_failure",
                severity="warn",
                detail=f"Campaign paused: the last {n} calls failed in a speech engine "
                f"({', '.join(sorted(set(failed)))}). Fix the engine, then resume the campaign.",
            )
        )


def next_task(campaign_id: int, now: datetime | None = None, enforce_hours: bool = True) -> int | None:
    """First queued task in the campaign that passes every gate right now (no side effects)."""
    with session() as s:
        tasks = s.scalars(
            select(CallTask)
            .where(CallTask.campaign_id == campaign_id, CallTask.status.in_(("queued", "callback_due")))
            .order_by(CallTask.id)
        ).all()
        for t in tasks:
            if check_can_call(s, t, now_utc=now, enforce_hours=enforce_hours).allowed:
                return t.id
    return None
