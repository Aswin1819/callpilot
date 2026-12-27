"""Campaign / CRM API (port 8106). Read by the Next.js dashboard.

    GET  /api/stats                      dashboard KPIs
    GET  /api/campaigns                  list with queue counts
    POST /api/campaigns                  {name, kind} -> queues eligible customers
    GET  /api/campaigns/{id}             campaign + its call queue, with live gate status per task
    POST /api/campaigns/{id}/status      {status: running|paused|done}
    GET  /api/campaigns/{id}/next-task   next task that passes every pre-call gate now
    POST /api/campaigns/{id}/simulate    run simulated callee personas against the agent (text)
    GET  /api/calls                      recent calls
    GET  /api/calls/{id}                 transcript, events, metrics, callbacks, follow-ups
    GET  /api/calls/{id}/recording       the WAV (only exists if the customer did not object)
    GET  /api/compliance/events          the compliance log (filter by severity / kind)
    GET  /api/dnc   POST /api/dnc        do-not-call list
    GET  /api/config                     which LLM/STT/TTS are active, voice server URL

Run:  uvicorn callpilot.api.main:app --port 8106
"""

from __future__ import annotations

from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..campaigns import service
from ..compliance.calling_rules import load_rules
from ..compliance.gates import check_can_call, local_time
from ..compliance.phone import to_e164
from ..config import get_settings
from ..db import (
    Call,
    Callback,
    CallTask,
    Campaign,
    ComplianceEvent,
    DoNotCall,
    FollowUp,
    Turn,
    init_db,
    session,
)


@asynccontextmanager
async def lifespan(_app):
    init_db()  # create tables if missing (idempotent)
    yield


app = FastAPI(title="CallPilot API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().web_origin, "http://127.0.0.1:3106"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def mask_phone(p: str) -> str:
    # +12125550101 -> (212) 555-01••   (fictional numbers, masked anyway: practise the habit)
    return f"({p[2:5]}) {p[5:8]}-{p[8:10]}••" if len(p) == 12 else "••••"


def iso(d: datetime | None) -> str | None:
    return d.isoformat() + "Z" if d else None


# ------------------------------------------------------------------ config / stats


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/config")
def config() -> dict:
    s = get_settings()
    provider = s.resolved_llm_provider
    model = {
        "anthropic": s.llm_model,
        "claude_code": f"{s.claude_code_model}, voice {s.voice_llm_model or s.claude_code_model}",
    }.get(provider, "offline")
    return {
        "llm": provider,
        "llm_model": model,
        "stt": s.stt_provider,
        "tts": s.tts_provider,
        "telephony": s.telephony_mode,
        "voice_ws": f"ws://localhost:{s.voice_port}",
        "voice_http": f"http://localhost:{s.voice_port}",
        "calling_window": [s.calling_window_start_hour, s.calling_window_end_hour],
        "calling_rules_states": len(load_rules()["states"]),  # plus a strict default for the rest
        "max_attempts": s.max_attempts_per_task,
        "company": s.company_name,
        "agent": s.agent_name,
    }


@app.get("/api/stats")
def stats() -> dict:
    with session() as s:
        calls = s.scalars(select(Call)).all()
        outcomes = Counter(c.outcome for c in calls)
        ttfa = [m for c in calls for m in (c.metrics or {}).get("ttfa_ms", [])]
        ttfa.sort()
        violations = s.scalar(
            select(func.count())
            .select_from(ComplianceEvent)
            .where(ComplianceEvent.severity == "violation", ComplianceEvent.kind != "audit_completed")
        )
        blocked = s.scalar(
            select(func.count()).select_from(ComplianceEvent).where(ComplianceEvent.kind.like("blocked_%"))
        )
        resolved = sum(
            outcomes[k]
            for k in ("renewed", "declined", "callback_scheduled", "wants_human", "wrong_person", "do_not_call")
        )
        return {
            "calls": len(calls),
            "outcomes": dict(outcomes),
            "resolution_rate": round(resolved / len(calls), 3) if calls else None,
            "success_rate": round(outcomes["renewed"] / len(calls), 3) if calls else None,
            "ttfa_p50_ms": ttfa[len(ttfa) // 2] if ttfa else None,
            "ttfa_p95_ms": ttfa[min(len(ttfa) - 1, int(len(ttfa) * 0.95))] if ttfa else None,
            "violations": violations,
            "blocked_attempts": blocked,
            "dnc_count": s.scalar(select(func.count()).select_from(DoNotCall)),
            "tasks_queued": s.scalar(select(func.count()).select_from(CallTask).where(CallTask.status == "queued")),
        }


# ------------------------------------------------------------------ campaigns


class CampaignIn(BaseModel):
    name: str
    kind: str


class StatusIn(BaseModel):
    status: str


def _campaign_summary(s, c: Campaign) -> dict:
    tasks = c.tasks
    return {
        "id": c.id,
        "name": c.name,
        "kind": c.kind,
        "status": c.status,
        "created_at": iso(c.created_at),
        "tasks": len(tasks),
        "by_status": dict(Counter(t.status for t in tasks)),
        "by_outcome": dict(Counter(t.outcome for t in tasks if t.outcome)),
        "attempts": sum(t.attempts for t in tasks),
    }


@app.get("/api/campaigns")
def list_campaigns() -> list[dict]:
    with session() as s:
        return [_campaign_summary(s, c) for c in s.scalars(select(Campaign).order_by(Campaign.id)).all()]


@app.post("/api/campaigns", status_code=201)
def create_campaign(body: CampaignIn) -> dict:
    with session() as s:
        try:
            c = service.create_campaign(s, body.name, body.kind)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        s.flush()
        s.refresh(c)
        return _campaign_summary(s, c)


@app.get("/api/campaigns/{cid}")
def get_campaign(cid: int, enforce_hours: bool = True) -> dict:
    with session() as s:
        c = s.get(Campaign, cid)
        if not c:
            raise HTTPException(404, "campaign not found")
        out = _campaign_summary(s, c)
        rows = []
        for t in sorted(c.tasks, key=lambda t: t.id):
            gate = check_can_call(s, t, enforce_hours=enforce_hours)
            lt = local_time(t.customer.timezone)
            rows.append(
                {
                    "id": t.id,
                    "customer": t.customer.full_name,
                    "phone": mask_phone(t.customer.phone),
                    "timezone": t.customer.timezone,
                    "local_time": lt.strftime("%H:%M"),
                    "state": t.customer.state,
                    "policy_number": t.policy.policy_number,
                    "line": t.policy.line,
                    "claim_number": t.claim.claim_number if t.claim else None,
                    "status": t.status,
                    "attempts": t.attempts,
                    "outcome": t.outcome,
                    "last_attempt_at": iso(t.last_attempt_at),
                    "blocked_reason": t.blocked_reason,
                    "gate": {"allowed": gate.allowed, "rule": gate.rule, "reason": gate.reason},
                }
            )
        out["queue"] = rows
        return out


@app.post("/api/campaigns/{cid}/status")
def set_campaign_status(cid: int, body: StatusIn) -> dict:
    if body.status not in ("draft", "running", "paused", "done"):
        raise HTTPException(400, "bad status")
    with session() as s:
        c = s.get(Campaign, cid)
        if not c:
            raise HTTPException(404, "campaign not found")
        c.status = body.status
        return _campaign_summary(s, c)


@app.get("/api/campaigns/{cid}/next-task")
def next_task(cid: int, enforce_hours: bool = True) -> dict:
    return {"task_id": service.next_task(cid, enforce_hours=enforce_hours)}


class SimulateIn(BaseModel):
    personas: list[str] | None = None  # persona ids from evals/personas.py; default: a mixed set
    limit: int = Field(6, ge=1, le=20)  # each simulated call can cost model calls


@app.post("/api/campaigns/{cid}/simulate")
async def simulate(cid: int, body: SimulateIn) -> dict:
    """Simulated callees (LLM-played customers, or scripted ones offline) over text. Never a real call."""
    from ..evals.harness import simulate_campaign

    return await simulate_campaign(cid, body.personas, body.limit)


# ------------------------------------------------------------------ calls


def _call_row(c: Call) -> dict:
    t = c.task
    dur = (c.ended_at - c.started_at).total_seconds() if c.ended_at else None
    return {
        "id": c.id,
        "task_id": t.id,
        "campaign_id": t.campaign_id,
        "campaign_kind": t.campaign.kind,
        "customer": t.customer.full_name,
        "channel": c.channel,
        "started_at": iso(c.started_at),
        "duration_s": round(dur, 1) if dur is not None else None,
        "state": c.state,
        "outcome": c.outcome,
        "verified": c.verified,
        "recording_consent": c.recording_consent,
        "has_recording": bool(c.recording_path),
        "violations": sum(1 for e in c.events if e.severity == "violation" and e.kind != "audit_completed"),
        "ttfa_p50_ms": (c.metrics or {}).get("ttfa_p50_ms"),
        "persona": (c.metrics or {}).get("persona"),
    }


@app.get("/api/calls")
def list_calls(limit: int = Query(100, le=500), campaign_id: int | None = None) -> list[dict]:
    with session() as s:
        q = select(Call).order_by(Call.id.desc()).limit(limit)
        if campaign_id:
            q = q.join(CallTask).where(CallTask.campaign_id == campaign_id)
        return [_call_row(c) for c in s.scalars(q).all()]


@app.get("/api/calls/{call_id}")
def get_call(call_id: int) -> dict:
    with session() as s:
        c = s.get(Call, call_id)
        if not c:
            raise HTTPException(404, "call not found")
        out = _call_row(c)
        out.update(
            {
                "ended_at": iso(c.ended_at),
                "outcome_notes": c.outcome_notes,
                "metrics": c.metrics or {},
                "policy_number": c.task.policy.policy_number,
                "phone": mask_phone(c.task.customer.phone),
                "timezone": c.task.customer.timezone,
                "turns": [
                    {
                        "idx": t.idx,
                        "speaker": t.speaker,
                        "text": t.text,
                        "at": iso(t.at),
                        "latency_ms": t.latency_ms,
                        "interrupted": t.interrupted,
                    }
                    for t in s.scalars(select(Turn).where(Turn.call_id == c.id).order_by(Turn.idx)).all()
                ],
                "events": [
                    {"id": e.id, "kind": e.kind, "severity": e.severity, "detail": e.detail, "at": iso(e.at)}
                    for e in sorted(c.events, key=lambda e: (e.at, e.id))
                ],
                "callbacks": [
                    {"requested_time": cb.requested_time, "created_at": iso(cb.created_at)}
                    for cb in s.scalars(select(Callback).where(Callback.call_id == c.id)).all()
                ],
                "follow_ups": [
                    {"kind": f.kind, "channel": f.channel, "url": f.url, "status": f.status}
                    for f in s.scalars(select(FollowUp).where(FollowUp.call_id == c.id)).all()
                ],
            }
        )
        return out


@app.get("/api/calls/{call_id}/recording")
def get_recording(call_id: int):
    with session() as s:
        c = s.get(Call, call_id)
        if not c or not c.recording_path:
            raise HTTPException(404, "no recording for this call")
        path = get_settings().recordings_dir / c.recording_path
    if not path.exists():
        raise HTTPException(404, "recording file missing")
    return FileResponse(path, media_type="audio/wav", filename=path.name)


# ------------------------------------------------------------------ compliance


@app.get("/api/compliance/events")
def compliance_events(
    severity: str | None = None, kind: str | None = None, limit: int = Query(300, le=2000)
) -> list[dict]:
    with session() as s:
        q = select(ComplianceEvent).order_by(ComplianceEvent.id.desc()).limit(limit)
        if severity:
            q = q.where(ComplianceEvent.severity == severity)
        if kind:
            q = q.where(ComplianceEvent.kind.like(f"{kind}%"))
        rows = s.scalars(q).all()
        out = []
        for e in rows:
            task = s.get(CallTask, e.task_id) if e.task_id else (e.call.task if e.call else None)
            out.append(
                {
                    "id": e.id,
                    "at": iso(e.at),
                    "kind": e.kind,
                    "severity": e.severity,
                    "detail": e.detail,
                    "call_id": e.call_id,
                    "task_id": e.task_id or (task.id if task else None),
                    "customer": task.customer.full_name if task else None,
                }
            )
        return out


class DncIn(BaseModel):
    phone: str
    reason: str = "Added manually"


@app.get("/api/dnc")
def list_dnc() -> list[dict]:
    with session() as s:
        return [
            {"phone": mask_phone(d.phone), "reason": d.reason, "source": d.source, "added_at": iso(d.added_at)}
            for d in s.scalars(select(DoNotCall).order_by(DoNotCall.added_at.desc())).all()
        ]


@app.post("/api/dnc", status_code=201)
def add_dnc(body: DncIn) -> dict:
    phone = to_e164(body.phone)
    if not phone:
        raise HTTPException(422, "Not a valid phone number. Use +1 212 555 0100 or 10 digits.")
    with session() as s:
        if not s.get(DoNotCall, phone):
            s.add(DoNotCall(phone=phone, reason=body.reason, source="internal"))
    return {"ok": True, "phone": mask_phone(phone)}
