"""The facts about one call, loaded once from the database.

Kept as a plain dataclass (no ORM objects) so the agent can be reasoned
about and tested without a live session, and so it is obvious which
fields are "secret" (only revealed after identity verification).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from sqlalchemy.orm import Session

from ..db import CallTask


def money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def spoken_date(d: date) -> str:
    return f"{d:%B} {d.day}, {d.year}"  # "March 14, 1984" (portable; %-d is not on Windows)


@dataclass
class CallContext:
    call_id: int
    task_id: int
    campaign_kind: str
    customer_id: int
    customer_name: str
    phone: str
    date_of_birth: date
    zip_code: str
    timezone: str
    policy_number: str
    policy_line: str
    policy_status: str
    annual_premium_cents: int
    renewal_date: date
    amount_due_cents: int
    premium_due_date: date | None
    claim_number: str | None = None
    claim_description: str | None = None
    missing_documents: list[str] = field(default_factory=list)

    @property
    def first_name(self) -> str:
        return self.customer_name.split()[0]

    def policy_summary(self) -> dict:
        """What lookup_policy returns once the caller is verified."""
        out = {
            "policy_number": self.policy_number,
            "line": self.policy_line,
            "status": self.policy_status,
            "annual_premium": money(self.annual_premium_cents),
            "renewal_date": spoken_date(self.renewal_date),
        }
        if self.amount_due_cents:
            out["amount_due"] = money(self.amount_due_cents)
            out["due_date"] = spoken_date(self.premium_due_date) if self.premium_due_date else None
        if self.claim_number:
            out["claim"] = {
                "claim_number": self.claim_number,
                "description": self.claim_description,
                "missing_documents": self.missing_documents,
            }
        return out

    def secrets(self) -> list[str]:
        """Strings that must not be spoken before verification (used by the guard and the audit)."""
        vals = [self.policy_number, money(self.annual_premium_cents), spoken_date(self.renewal_date)]
        if self.amount_due_cents:
            vals.append(money(self.amount_due_cents))
        if self.claim_number:
            vals += [self.claim_number, self.claim_description or ""]
            vals += self.missing_documents
        return [v for v in vals if v]

    @classmethod
    def from_task(cls, s: Session, task: CallTask, call_id: int) -> CallContext:
        c, p, cl = task.customer, task.policy, task.claim
        return cls(
            call_id=call_id,
            task_id=task.id,
            campaign_kind=task.campaign.kind,
            customer_id=c.id,
            customer_name=c.full_name,
            phone=c.phone,
            date_of_birth=c.date_of_birth,
            zip_code=c.zip_code,
            timezone=c.timezone,
            policy_number=p.policy_number,
            policy_line=p.line,
            policy_status=p.status,
            annual_premium_cents=p.annual_premium_cents,
            renewal_date=p.renewal_date,
            amount_due_cents=p.amount_due_cents,
            premium_due_date=p.premium_due_date,
            claim_number=cl.claim_number if cl else None,
            claim_description=cl.description if cl else None,
            missing_documents=list(cl.missing_documents) if cl else [],
        )
