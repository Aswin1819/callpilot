"""Regression tests for the real-world scenario pass (docs/scenarios.md, docs/edge-cases.md).

One test per fix. Each name says the behaviour a real insurer's outbound team expects.
"""

import asyncio
from datetime import timedelta

from helpers import close, open_call, say, task_for

from callpilot.agent import prompts
from callpilot.agent.llm import Done, TextDelta
from callpilot.campaigns import service
from callpilot.compliance.audit import audit_call
from callpilot.compliance.gates import check_can_call
from callpilot.db import Callback, CallTask, Campaign, ComplianceEvent, Customer, Policy, Turn, session, utcnow


def _events(call_id: int) -> list[str]:
    with session() as s:
        return [e.kind for e in s.query(ComplianceEvent).filter_by(call_id=call_id)]


async def _verify_priya(sess):
    await say(sess, "Yes, this is Priya.")
    await say(sess, "June 30th, 1991, and the zip is 94110.")
    assert sess.verified


# ---------------------------------------------------------------- outcomes a real campaign needs


async def test_declined_is_its_own_outcome_and_is_not_retried():
    """Before: "no thanks" had no valid outcome; the fake booked a callback, so the customer got called again."""
    s = open_call()
    await say(s, "Yes, this is Maria.")
    await say(s, "March 14th, 1984, zip 10027.")
    r = await say(s, "No thanks, I'm not interested.")
    assert s.outcome == "declined" and s.ended
    assert "Thanks for your time" in r
    close(s)
    with session() as db:
        assert db.get(CallTask, s.ctx.task_id).status == "completed"
        assert db.query(Callback).count() == 0
    assert audit_call(s.ctx.call_id).passed


async def test_billing_dispute_goes_to_a_human_without_arguing():
    s = open_call("Priya Raman", "premium_due")
    await _verify_priya(s)
    await say(s, "That's wrong, I already paid that last week.")
    assert s.outcome == "wants_human"
    assert "escalated_to_human" in _events(s.ctx.call_id)


async def test_family_member_gets_a_callback_and_no_details():
    s = open_call("Daniel Whitfield", "renewal_reminder")
    r = await say(s, "This is his son. He's not home right now, maybe try tomorrow evening.")
    assert s.outcome == "callback_scheduled" and not s.verified and s.policy is None
    assert "$" not in r and "life" not in r.lower()
    close(s)
    assert audit_call(s.ctx.call_id).passed


async def test_voicemail_hangs_up_without_leaving_anything():
    s = open_call()
    r = await say(s, "Hi, you've reached Maria. I can't take the phone right now, leave a message after the tone.")
    assert r == "" and s.outcome == "voicemail" and s.ended
    close(s)
    with session() as db:
        agent_turns = db.query(Turn).filter_by(call_id=s.ctx.call_id, speaker="agent").count()
        task = db.get(CallTask, s.ctx.task_id)
    assert agent_turns == 1  # only the opening; nothing said to the machine
    assert task.status == "queued" and task.attempts == 1  # retried later, counts as an attempt
    assert "voicemail_detected" in _events(s.ctx.call_id)
    assert audit_call(s.ctx.call_id).passed


# ---------------------------------------------------------------- card data (PCI)


class _SpyLLM:
    """Wraps the fake LLM and keeps every message list it was sent."""

    name = "spy"

    def __init__(self):
        from callpilot.agent.llm import FakeLLM

        self.inner, self.seen = FakeLLM(), []

    async def stream(self, system, messages, tools, state):
        self.seen.append(repr(messages))
        async for ev in self.inner.stream(system, messages, tools, state):
            yield ev


async def test_card_number_is_never_stored_or_sent_to_the_model():
    spy, events = _SpyLLM(), []
    s = open_call("Priya Raman", "premium_due", llm=spy, events=events)
    await _verify_priya(s)
    r = await say(s, "Can I just pay now? My card is 4111 1111 1111 1111, expires 04/27, CVV 123.")
    assert prompts.card_warning_line() in r
    with session() as db:
        texts = " ".join(t.text for t in db.query(Turn).filter_by(call_id=s.ctx.call_id))
    for leaked in ("4111", "1111", "04/27", "123"):
        assert leaked not in texts
        assert all(leaked not in m for m in spy.seen)
    assert "card_data_suppressed" in _events(s.ctx.call_id)
    assert {"type": "recording", "enabled": False} in [
        {k: e[k] for k in ("type", "enabled")} for e in events if e["type"] == "recording"
    ]


async def test_card_number_in_digit_words_is_removed_too():
    s = open_call("Priya Raman", "premium_due")
    await _verify_priya(s)
    words = " ".join(["four"] + ["one"] * 15)
    await say(s, f"the number is {words}")
    with session() as db:
        texts = " ".join(t.text for t in db.query(Turn).filter_by(call_id=s.ctx.call_id, speaker="customer"))
    assert "one one one" not in texts and "[card number removed]" in texts


async def test_agent_never_reads_a_card_number_back():
    class EchoLLM:
        name = "echo"

        async def stream(self, system, messages, tools, state):
            yield TextDelta("Sure, I have your card 4111 1111 1111 1111 noted.")
            yield Done("end_turn")

    s = open_call("Priya Raman", "premium_due", llm=EchoLLM())
    s.verified = True  # the guard must hold in every stage
    r = await say(s, "ok")
    assert "4111" not in r and r == prompts.card_warning_line()
    assert "guardrail_blocked_output" in _events(s.ctx.call_id)


# ---------------------------------------------------------------- audio realities: noise, silence, failures


async def test_noise_tags_from_stt_are_not_a_turn():
    s = open_call()
    for noise in ("[BLANK_AUDIO]", "(upbeat music)", "*cough*", "..."):
        assert await say(s, noise) == ""
    assert s.customer_turns == 0
    with session() as db:
        assert db.query(Turn).filter_by(call_id=s.ctx.call_id, speaker="customer").count() == 0


async def test_silence_checks_in_once_then_ends_and_retries_later():
    s = open_call()
    assert s.on_silence() == prompts.still_there_line() and not s.ended
    await say(s, "Sorry, yes, I'm here.")  # speaking resets the count
    assert s.on_silence() == prompts.still_there_line()
    assert s.on_silence() == prompts.lost_you_line()
    assert s.ended and s.outcome == "no_outcome"
    assert s.on_silence() is None
    close(s)
    with session() as db:
        assert db.get(CallTask, s.ctx.task_id).status == "queued"
    assert "silence_timeout" in _events(s.ctx.call_id)


async def test_voice_loop_says_still_there_after_silence():
    from callpilot.agent.llm import FakeLLM
    from callpilot.voice.brain_processor import AgentBrainProcessor

    s = open_call(llm=FakeLLM())
    brain = AgentBrainProcessor(s, silence_timeout_s=0.01, end_grace_s=0.01)
    pushed = []

    async def push_frame(frame, direction=None):
        pushed.append(frame)

    brain.push_frame = push_frame
    brain.create_task = lambda coro: asyncio.get_running_loop().create_task(coro)
    await brain._silence_wait()
    await brain._silence_wait()
    await asyncio.sleep(0.5)  # let the end task run (it waits 0.2 s for the page message to flush)
    spoken_lines = [getattr(f, "text", None) for f in pushed]
    assert prompts.still_there_line() in spoken_lines and prompts.lost_you_line() in spoken_lines
    assert "EndWorkerFrame" in [type(f).__name__ for f in pushed]


async def test_two_model_failures_in_a_row_book_a_callback():
    class BrokenLLM:
        name = "broken"

        async def stream(self, system, messages, tools, state):
            raise TimeoutError("Claude Code sent nothing for 15 s")
            yield  # pragma: no cover

    s = open_call(llm=BrokenLLM())
    await say(s, "Yes, this is Maria.")
    assert not s.ended
    r = await say(s, "Hello?")
    assert r == prompts.technical_callback_line()
    assert s.ended and s.outcome == "callback_scheduled"
    with session() as db:
        assert db.query(Callback).count() == 1


def test_voice_model_timeout_is_short():
    from callpilot.agent.claude_code import ClaudeCodeLLM
    from callpilot.config import get_settings

    assert get_settings().voice_llm_timeout_s <= 20
    assert ClaudeCodeLLM(transport="cli", cli_path="claude", timeout_s=15).timeout_s == 15


# ---------------------------------------------------------------- campaign-level guards


def _premium_campaign_for_maria() -> int:
    """Give Maria a payment due too, and queue it in a new premium campaign. Returns her new task id."""
    with session() as s:
        maria = s.query(Customer).filter_by(full_name="Maria Delgado").one()
        s.query(Policy).filter_by(customer_id=maria.id).one().amount_due_cents = 15_350
        s.flush()
        camp = service.create_campaign(s, name="Premium - extra run", kind="premium_due")
        return s.query(CallTask).filter_by(campaign_id=camp.id, customer_id=maria.id).one().id


async def test_same_person_is_not_called_twice_in_a_few_hours_across_campaigns():
    premium_task = _premium_campaign_for_maria()
    s = open_call()  # renewal call to Maria
    await say(s, "Yes, this is Maria, but I'm busy, call me back tomorrow.")
    close(s)
    res = service.start_call(premium_task, "simulated", enforce_hours=False)
    assert not res.decision.allowed and res.decision.rule == "recently_called"
    later = utcnow() + timedelta(hours=5)
    assert service.start_call(premium_task, "simulated", enforce_hours=False, now=later).decision.allowed


def test_a_second_campaign_does_not_queue_the_same_policy_twice():
    with session() as s:
        before = s.query(CallTask).count()
        camp = service.create_campaign(s, name="Renewals again", kind="renewal_reminder")
        assert s.query(CallTask).filter_by(campaign_id=camp.id).count() == 0
        assert s.query(CallTask).count() == before


async def test_opt_out_in_one_campaign_blocks_every_campaign():
    premium_task = _premium_campaign_for_maria()
    s = open_call()
    await say(s, "Stop calling me.")
    close(s)
    later = utcnow() + timedelta(hours=5)
    res = service.start_call(premium_task, "simulated", enforce_hours=False, now=later)
    assert not res.decision.allowed and res.decision.rule == "dnc"


def test_unknown_timezone_fails_closed_instead_of_crashing():
    tid = task_for("Maria Delgado", "renewal_reminder")
    with session() as s:
        task = s.get(CallTask, tid)
        task.customer.timezone = "Mars/Olympus_Mons"
        s.flush()
        d = check_can_call(s, task)
        assert not d.allowed and d.rule == "bad_timezone"


def test_campaign_paused_mid_run_stops_the_next_call():
    tid = task_for("Maria Delgado", "renewal_reminder")
    with session() as s:
        s.get(CallTask, tid).campaign.status = "paused"
    res = service.start_call(tid, "simulated", enforce_hours=False)
    assert not res.decision.allowed and res.decision.rule == "campaign_inactive"
    with session() as s:
        camp_id = s.get(CallTask, tid).campaign_id
        assert s.get(Campaign, camp_id).status == "paused"


async def test_card_warning_is_said_once_and_the_model_is_told():
    spy = _SpyLLM()
    s = open_call("Priya Raman", "premium_due", llm=spy)
    await _verify_priya(s)
    await say(s, "My card is 4111 1111 1111 1111.")
    assert "you already said" in spy.seen[-1] and "Do not repeat it" in spy.seen[-1]


async def test_a_new_campaign_does_not_requeue_someone_who_just_disputed():
    """Found in the S5 run: Priya disputed her premium and went to a person; a new premium campaign queued her again."""
    s = open_call("Priya Raman", "premium_due")
    await _verify_priya(s)
    await say(s, "That's wrong, I already paid that last week.")
    close(s)
    with session() as db:
        camp = service.create_campaign(db, name="Premium - second run", kind="premium_due")
        names = [t.customer.full_name for t in db.query(CallTask).filter_by(campaign_id=camp.id)]
    assert "Priya Raman" not in names
