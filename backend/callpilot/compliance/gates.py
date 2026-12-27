"""Pre-call gates: may we dial this task right now?

Every attempt (browser, simulated or telephony) goes through
``check_can_call`` first. Each rule returns a reason string the dashboard
and the compliance log show verbatim, so an auditor can see *why* a call
did or did not happen.

Rules, in order (first failure wins):
  1. task already finished (completed / exhausted)
  2. the number is on the do-not-call list
  3. retry limit reached (MAX_ATTEMPTS_PER_TASK)
  4. too soon since the last attempt (MIN_HOURS_BETWEEN_ATTEMPTS)
  5. the same person was called for another task (another campaign) within that gap
  6. the customer's timezone is unknown (fail closed: we cannot know their local time)
  7. outside the callee's local calling window: the strictest of the federal
     floor (8 am - 9 pm), the company window (CALLING_WINDOW_*, default 9-8)
     and the customer's state rule (calling_rules.json: hours, Sundays, holidays)

Rule 7 uses the *customer's* timezone, never the server's. The state table is
illustrative, not legal advice; see calling_rules.py and DECISIONS.md D18.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..db import CallTask, DoNotCall, utcnow
from .calling_rules import check_window
from .phone import to_e164


@dataclass
class GateDecision:
    allowed: bool
    rule: str  # ok | finished | campaign_inactive | dnc | retry_limit | too_soon | recently_called | bad_timezone | outside_hours
    reason: str  # human-readable


def local_time(tz: str, now_utc: datetime | None = None) -> datetime:
    now_utc = now_utc or utcnow()
    return now_utc.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(tz))


def within_calling_window(
    tz: str, now_utc: datetime | None = None, settings: Settings | None = None, state: str | None = None
) -> bool:
    """Company window plus federal floor plus the state rule (conservative default when state is None)."""
    return window_decision(tz, state, now_utc, settings).allowed


def window_decision(tz: str, state: str | None, now_utc: datetime | None = None, settings: Settings | None = None):
    s = settings or get_settings()
    return check_window(tz, state, now_utc or utcnow(), s.calling_window_start_hour, s.calling_window_end_hour)


def valid_timezone(tz: str | None) -> bool:
    try:
        ZoneInfo(tz or "")
        return bool(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return False


def is_on_dnc(session: Session, phone: str) -> bool:
    return session.get(DoNotCall, to_e164(phone) or phone) is not None


def check_can_call(
    session: Session,
    task: CallTask,
    now_utc: datetime | None = None,
    settings: Settings | None = None,
    enforce_hours: bool = True,
) -> GateDecision:
    s = settings or get_settings()
    now_utc = now_utc or utcnow()
    if task.status in ("completed", "exhausted"):
        return GateDecision(False, "finished", f"Task already {task.status}.")
    if task.campaign is not None and task.campaign.status in ("paused", "done"):
        return GateDecision(False, "campaign_inactive", f"The campaign is {task.campaign.status}.")
    if is_on_dnc(session, task.customer.phone):
        return GateDecision(False, "dnc", "Number is on the do-not-call list.")
    if task.attempts >= s.max_attempts_per_task:
        return GateDecision(False, "retry_limit", f"Reached the limit of {s.max_attempts_per_task} attempts.")
    if task.last_attempt_at and now_utc - task.last_attempt_at < timedelta(hours=s.min_hours_between_attempts):
        return GateDecision(False, "too_soon", f"Last attempt was under {s.min_hours_between_attempts} h ago.")
    gap_start = now_utc - timedelta(hours=s.min_hours_between_attempts)
    other = session.scalar(
        select(CallTask.id).where(
            CallTask.customer_id == task.customer_id,
            CallTask.id != task.id,
            CallTask.last_attempt_at > gap_start,
        )
    )
    if other is not None:
        return GateDecision(
            False,
            "recently_called",
            f"This customer was called for another task in the last {s.min_hours_between_attempts} h.",
        )
    if not valid_timezone(task.customer.timezone):
        return GateDecision(False, "bad_timezone", f"Unknown timezone {task.customer.timezone!r}: local time unknown.")
    if enforce_hours:
        w = window_decision(task.customer.timezone, task.customer.state, now_utc, s)
        if not w.allowed:
            return GateDecision(False, "outside_hours", w.reason)
    return GateDecision(True, "ok", "All pre-call checks passed.")
