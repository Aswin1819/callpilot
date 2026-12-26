"""Database models and session helper (SQLAlchemy 2.0, sync).

One schema works on both Postgres (docker compose) and SQLite (no-Docker
path). Everything is synchronous on purpose: the writes are tiny and rare
(a few per call turn), and sync code is far easier to read and debug. The
voice server wraps calls in ``asyncio.to_thread`` where it matters.

The tables mirror what a small insurance agency's CRM would hold:

    Customer 1--* Policy 1--* Claim
    Campaign 1--* CallTask *--1 Customer      (the outbound queue)
    CallTask 1--* Call 1--* Turn              (attempts and transcripts)
    Call 1--* ComplianceEvent                 (the audit trail)
    DoNotCall, Callback, FollowUp             (side effects of calls)
"""

from __future__ import annotations

import enum
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

from .config import get_settings

_last_now: datetime | None = None
_now_lock = threading.Lock()


def utcnow() -> datetime:
    """Naive UTC (stored that way everywhere), strictly increasing within this process.

    The Windows clock can tick only every ~15 ms, so a tool's event and the turn spoken right after it
    could share a timestamp, and the audit, which orders turns and events by time, could then read them
    in the wrong order. Nudging ties forward by a microsecond keeps the real order.
    """
    global _last_now
    with _now_lock:
        now = datetime.now(UTC).replace(tzinfo=None)
        if _last_now is not None and now <= _last_now:
            now = _last_now + timedelta(microseconds=1)
        _last_now = now
        return now


class Base(DeclarativeBase):
    pass


class CampaignKind(enum.StrEnum):
    renewal_reminder = "renewal_reminder"
    missing_documents = "missing_documents"
    premium_due = "premium_due"


class Outcome(enum.StrEnum):
    """The outcomes a call may end with. The agent can record the first six; the last two are set by code."""

    renewed = "renewed"  # customer confirmed renewal / payment / will upload docs
    declined = "declined"  # verified customer said no; not called again in this campaign
    callback_scheduled = "callback_scheduled"
    wants_human = "wants_human"
    wrong_person = "wrong_person"
    do_not_call = "do_not_call"
    voicemail = "voicemail"  # reached a machine; nothing left on it, retried later
    no_outcome = "no_outcome"  # dropped, silent line or technical failure; retried later


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(20), unique=True)  # always 555-01xx fictional numbers
    email: Mapped[str] = mapped_column(String(160))
    date_of_birth: Mapped[date] = mapped_column(Date)
    zip_code: Mapped[str] = mapped_column(String(10))
    state: Mapped[str] = mapped_column(String(2))
    timezone: Mapped[str] = mapped_column(String(40))
    policies: Mapped[list[Policy]] = relationship(back_populates="customer")


class Policy(Base):
    __tablename__ = "policies"
    id: Mapped[int] = mapped_column(primary_key=True)
    policy_number: Mapped[str] = mapped_column(String(20), unique=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    line: Mapped[str] = mapped_column(String(20))  # auto | home | renters | life
    status: Mapped[str] = mapped_column(String(20))  # active | pending_renewal | lapsed
    annual_premium_cents: Mapped[int] = mapped_column(Integer)
    renewal_date: Mapped[date] = mapped_column(Date)
    amount_due_cents: Mapped[int] = mapped_column(Integer, default=0)
    premium_due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    customer: Mapped[Customer] = relationship(back_populates="policies")
    claims: Mapped[list[Claim]] = relationship(back_populates="policy")


class Claim(Base):
    __tablename__ = "claims"
    id: Mapped[int] = mapped_column(primary_key=True)
    claim_number: Mapped[str] = mapped_column(String(20), unique=True)
    policy_id: Mapped[int] = mapped_column(ForeignKey("policies.id"))
    status: Mapped[str] = mapped_column(String(30))
    description: Mapped[str] = mapped_column(String(200))
    missing_documents: Mapped[list] = mapped_column(JSON, default=list)
    policy: Mapped[Policy] = relationship(back_populates="claims")


class Campaign(Base):
    __tablename__ = "campaigns"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft|running|paused|done
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    tasks: Mapped[list[CallTask]] = relationship(back_populates="campaign")


class CallTask(Base):
    """One customer to reach in one campaign. A task may take several call attempts."""

    __tablename__ = "call_tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"))
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    policy_id: Mapped[int] = mapped_column(ForeignKey("policies.id"))
    claim_id: Mapped[int | None] = mapped_column(ForeignKey("claims.id"), nullable=True)
    # queued | in_progress | completed | blocked | exhausted
    status: Mapped[str] = mapped_column(String(20), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(30), nullable=True)
    blocked_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    campaign: Mapped[Campaign] = relationship(back_populates="tasks")
    customer: Mapped[Customer] = relationship()
    policy: Mapped[Policy] = relationship()
    claim: Mapped[Claim | None] = relationship()
    calls: Mapped[list[Call]] = relationship(back_populates="task")


class Call(Base):
    __tablename__ = "calls"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("call_tasks.id"))
    channel: Mapped[str] = mapped_column(String(20))  # browser | simulated | twilio
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    state: Mapped[str] = mapped_column(String(30), default="greeting")
    outcome: Mapped[str] = mapped_column(String(30), default=Outcome.no_outcome.value)
    outcome_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    recording_consent: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    recording_path: Mapped[str | None] = mapped_column(String(300), nullable=True)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    task: Mapped[CallTask] = relationship(back_populates="calls")
    turns: Mapped[list[Turn]] = relationship(back_populates="call", order_by="Turn.idx")
    events: Mapped[list[ComplianceEvent]] = relationship(back_populates="call")


class Turn(Base):
    __tablename__ = "turns"
    id: Mapped[int] = mapped_column(primary_key=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id"))
    idx: Mapped[int] = mapped_column(Integer)
    speaker: Mapped[str] = mapped_column(String(10))  # agent | customer | tool
    text: Mapped[str] = mapped_column(Text)  # ALWAYS stored redacted
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    interrupted: Mapped[bool] = mapped_column(Boolean, default=False)
    call: Mapped[Call] = relationship(back_populates="turns")


class ComplianceEvent(Base):
    __tablename__ = "compliance_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    call_id: Mapped[int | None] = mapped_column(ForeignKey("calls.id"), nullable=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("call_tasks.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(10), default="info")  # info | warn | block
    detail: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    call: Mapped[Call | None] = relationship(back_populates="events")


class DoNotCall(Base):
    __tablename__ = "do_not_call"
    phone: Mapped[str] = mapped_column(String(20), primary_key=True)
    reason: Mapped[str] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(String(40))  # customer_request | internal | national_registry
    added_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Callback(Base):
    __tablename__ = "callbacks"
    id: Mapped[int] = mapped_column(primary_key=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id"))
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    requested_time: Mapped[str] = mapped_column(String(120))  # as the customer said it
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class FollowUp(Base):
    __tablename__ = "follow_ups"
    id: Mapped[int] = mapped_column(primary_key=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id"))
    kind: Mapped[str] = mapped_column(String(30))  # renewal_link | upload_link | payment_link
    channel: Mapped[str] = mapped_column(String(10))  # sms | email
    url: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), default="stubbed_not_sent")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# --- engine / session --------------------------------------------------------

_engine = None
_Session: sessionmaker | None = None


def engine():
    global _engine, _Session
    if _engine is None:
        url = get_settings().database_url
        kwargs = {"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {}
        _engine = create_engine(url, pool_pre_ping=True, **kwargs)
        if url.startswith("sqlite"):

            @event.listens_for(_engine, "connect")
            def _sqlite_pragmas(dbapi_conn, _):  # WAL lets the API and voice server share the file
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA busy_timeout=5000")
                cur.close()

        _Session = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def reset_engine() -> None:
    """Tests call this after changing DATABASE_URL."""
    global _engine, _Session
    if _engine is not None:
        _engine.dispose()
    _engine, _Session = None, None


def init_db() -> None:
    Base.metadata.create_all(engine())


@contextmanager
def session() -> Iterator[Session]:
    engine()
    assert _Session is not None
    s = _Session()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
