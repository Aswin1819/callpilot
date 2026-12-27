"""Everything a call writes to the database, in one place.

The agent (session.py) only talks to this class, never to SQLAlchemy
directly. That keeps the conversation logic readable and gives one choke
point where redaction is applied: ``add_turn`` redacts before writing, so
an unredacted transcript can never reach the database by accident.
"""

from __future__ import annotations

import secrets as _secrets
from datetime import date

from ..compliance.phone import to_e164
from ..compliance.redact import redact
from ..db import Call, Callback, CallTask, ComplianceEvent, DoNotCall, FollowUp, Turn, session, utcnow


class CallStore:
    def __init__(self, call_id: int, task_id: int):
        self.call_id = call_id
        self.task_id = task_id
        self._idx = 0
        self._dob: date | None = None
        self._dob_loaded = False

    def _customer_dob(self) -> date | None:
        """The customer's date of birth, so agent turns can keep business dates but never this one (D20)."""
        if not self._dob_loaded:
            with session() as s:
                task = s.get(CallTask, self.task_id)
                self._dob = task.customer.date_of_birth if task else None
            self._dob_loaded = True
        return self._dob

    def _redact_turn(self, speaker: str, text: str) -> tuple[str, list[str]]:
        if speaker == "agent":
            return redact(text, speaker="agent", dob=self._customer_dob())
        return redact(text)

    def add_turn(self, speaker: str, text: str, latency_ms: int | None = None) -> tuple[int, str]:
        clean, fired = self._redact_turn(speaker, text)
        with session() as s:
            t = Turn(call_id=self.call_id, idx=self._idx, speaker=speaker, text=clean, latency_ms=latency_ms)
            s.add(t)
            if fired and speaker == "customer":
                s.add(
                    ComplianceEvent(
                        call_id=self.call_id,
                        task_id=self.task_id,
                        kind="pii_redacted",
                        detail=f"Redacted from customer turn: {', '.join(fired)}",
                    )
                )
            s.flush()
            turn_id = t.id
        self._idx += 1
        return turn_id, clean

    def mark_turn_interrupted(self, turn_id: int, spoken_text: str | None = None) -> None:
        with session() as s:
            t = s.get(Turn, turn_id)
            if t:
                t.interrupted = True
                if spoken_text is not None:
                    t.text = self._redact_turn(t.speaker, spoken_text)[0] + " [interrupted]"

    def add_event(self, kind: str, detail: str = "", severity: str = "info") -> None:
        with session() as s:
            s.add(
                ComplianceEvent(
                    call_id=self.call_id, task_id=self.task_id, kind=kind, severity=severity, detail=redact(detail)[0]
                )
            )

    def update_call(self, **fields) -> None:
        with session() as s:
            call = s.get(Call, self.call_id)
            for k, v in fields.items():
                setattr(call, k, v)

    def merge_metrics(self, **metrics) -> None:
        with session() as s:
            call = s.get(Call, self.call_id)
            call.metrics = {**(call.metrics or {}), **metrics}

    def add_dnc(self, phone: str, reason: str) -> None:
        with session() as s:
            phone = to_e164(phone) or phone
            if not s.get(DoNotCall, phone):
                s.add(DoNotCall(phone=phone, reason=reason, source="customer_request"))

    def add_callback(self, customer_id: int, requested_time: str) -> None:
        with session() as s:
            s.add(Callback(call_id=self.call_id, customer_id=customer_id, requested_time=requested_time[:120]))

    def add_follow_up(self, kind: str, channel: str) -> str:
        # Stub: a real deployment would call an SMS/email provider here. We only record intent.
        url = f"https://links.example.invalid/{kind.replace('_link', '')}/{_secrets.token_urlsafe(8)}"
        with session() as s:
            s.add(FollowUp(call_id=self.call_id, kind=kind, channel=channel, url=url))
        return url

    def finish(self, outcome: str, notes: str | None) -> None:
        self.update_call(ended_at=utcnow(), outcome=outcome, outcome_notes=notes, state="ended")
