"""Shared test helpers: start a call for a scenario customer and talk to it in text."""

from callpilot.agent.llm import FakeLLM
from callpilot.agent.session import CallSession
from callpilot.agent.store import CallStore
from callpilot.campaigns import service
from callpilot.db import CallTask, Campaign, Customer, session


def task_for(customer_name: str, kind: str) -> int:
    with session() as s:
        c = s.query(Customer).filter_by(full_name=customer_name).one()
        camp = s.query(Campaign).filter_by(kind=kind).one()
        return s.query(CallTask).filter_by(customer_id=c.id, campaign_id=camp.id).one().id


def open_call(customer_name="Maria Delgado", kind="renewal_reminder", llm=None, events=None):
    res = service.start_call(task_for(customer_name, kind), "simulated", enforce_hours=False)
    assert res.decision.allowed, res.decision.reason
    sess = CallSession(
        res.ctx,
        llm or FakeLLM(),
        CallStore(res.call_id, res.ctx.task_id),
        on_event=(events.append if events is not None else None),
    )
    sess.start()
    return sess


async def say(sess, text) -> str:
    return " ".join([s async for s in sess.respond(text)])


def close(sess):
    service.finish_call(sess.ctx.call_id, sess.outcome or "no_outcome", sess.outcome_notes)
