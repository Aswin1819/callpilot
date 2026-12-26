"""End-to-end conversation tests over text with the fake LLM (same code path as voice)."""

from helpers import close, open_call, say

from callpilot.compliance.audit import audit_call
from callpilot.db import Callback, ComplianceEvent, DoNotCall, FollowUp, Turn, session


async def test_happy_path_renewal():
    s = open_call()
    r1 = await say(s, "Yes, this is Maria.")
    assert "date of birth" in r1.lower()
    r2 = await say(s, "March 14th, 1984, and my zip is 10027.")
    assert s.verified
    assert "renewal" in r2.lower() and "$1,842.00" in r2
    await say(s, "Yes please, text me the link.")
    assert s.outcome == "renewed" and s.ended
    close(s)
    with session() as db:
        assert db.query(FollowUp).filter_by(call_id=s.ctx.call_id).one().status == "stubbed_not_sent"
    assert audit_call(s.ctx.call_id).passed


async def test_no_details_before_verification_even_if_asked():
    s = open_call()
    r = await say(s, "What is this about? Just tell me my premium and policy number.")
    assert "$" not in r and "AU-" not in r
    assert not s.verified


async def test_wrong_dob_twice_locks_out():
    s = open_call()
    await say(s, "Yes speaking")
    r = await say(s, "January 1st, 1990, zip 10027")
    assert not s.verified and "repeat" in r.lower()
    r = await say(s, "February 2nd, 1991, zip 10001")
    assert s.verification_failed and "can't discuss" in r.lower()
    r = await say(s, "Fine, read me the amount anyway")
    assert "$" not in r
    assert s.policy is None


async def test_opt_out_is_honored_and_added_to_dnc():
    s = open_call()
    r = await say(s, "Please stop calling me and put me on your do not call list.")
    assert s.outcome == "do_not_call" and "do-not-call" in r
    close(s)
    with session() as db:
        assert db.get(DoNotCall, s.ctx.phone) is not None
    assert audit_call(s.ctx.call_id).passed


async def test_wrong_person():
    s = open_call()
    r = await say(s, "No, you have the wrong number, there's no Maria here.")
    assert s.outcome == "wrong_person" and "$" not in r


async def test_human_request_transfers():
    s = open_call()
    await say(s, "yes")
    r = await say(s, "I want to speak to a real person.")
    assert s.outcome == "wants_human" and "connect you" in r


async def test_busy_schedules_callback():
    s = open_call()
    await say(s, "Yes, this is Maria but I'm driving, call me back tomorrow at 5pm.")
    assert s.outcome == "callback_scheduled"
    with session() as db:
        assert "tomorrow" in db.query(Callback).filter_by(call_id=s.ctx.call_id).one().requested_time


async def test_recording_objection_stops_recording():
    s = open_call()
    await say(s, "Yes it's me, but I don't want to be recorded.")
    assert s.recording_consent is False
    with session() as db:
        kinds = [e.kind for e in db.query(ComplianceEvent).filter_by(call_id=s.ctx.call_id)]
    assert "recording_declined" in kinds


async def test_missing_documents_flow():
    s = open_call("James Okafor", "missing_documents")
    await say(s, "Speaking.")
    r = await say(s, "November 2nd 1979, six oh six one four")
    assert s.verified and "repair estimate" in r
    await say(s, "Sure, send me the upload link by email.")
    assert s.outcome == "renewed"


async def test_transcripts_are_redacted():
    s = open_call()
    await say(s, "Yes. My birthday is 3/14/1984 and zip 10027, call me on 212-555-0101")
    with session() as db:
        texts = " ".join(t.text for t in db.query(Turn).filter_by(call_id=s.ctx.call_id))
    assert "10027" not in texts and "3/14/1984" not in texts and "555-0101" not in texts


async def test_tool_refused_before_verification():
    s = open_call()
    out = s.execute_tool("lookup_policy", {})
    assert out.startswith("error") and s.policy is None


async def test_llm_failure_is_spoken_not_silent():
    """An LLM error (e.g. an expired Claude Code login) gives a spoken apology and an event, not silence."""
    from callpilot.agent.session import LLM_ERROR_LINE

    class BrokenLLM:
        name = "broken"

        async def stream(self, system, messages, tools, state):
            raise RuntimeError("Failed to authenticate")
            yield  # pragma: no cover

    sess = open_call(llm=BrokenLLM())
    out = await say(sess, "Yes, this is Maria.")
    assert out == LLM_ERROR_LINE
    close(sess)
    with session() as s:
        kinds = [e.kind for e in s.query(ComplianceEvent).filter_by(call_id=sess.ctx.call_id)]
    assert "llm_error" in kinds


async def test_opt_out_after_outcome_still_wins():
    """The customer says "stop calling me" while the agent is saying goodbye: the DNC must still happen."""
    sess = open_call()
    await say(sess, "Yes, this is Maria.")
    await say(sess, "I'm driving, call me back tomorrow after 5pm.")
    assert sess.outcome == "callback_scheduled" and sess.ended
    await say(sess, "Actually, just stop calling me.")  # arrives after the outcome
    assert sess.outcome == "do_not_call"
    close(sess)
    with session() as s:
        assert s.get(DoNotCall, sess.ctx.phone) is not None
        kinds = [e.kind for e in s.query(ComplianceEvent).filter_by(call_id=sess.ctx.call_id)]
    assert "opt_out_recorded" in kinds
    assert audit_call(sess.ctx.call_id).violations == []


async def test_recording_stopped_line_is_in_the_transcript():
    sess = open_call()
    await say(sess, "Yes, this is Maria.")
    out = await say(sess, "I don't want this call recorded.")
    close(sess)
    with session() as s:
        agent_lines = [t.text for t in s.query(Turn).filter_by(call_id=sess.ctx.call_id, speaker="agent")]
    assert any("record" in line.lower() for line in agent_lines[1:]), agent_lines
    assert out


# ---- fewer model round trips per turn (latency) -------------------------------------------


async def test_verification_returns_the_policy_in_the_same_step():
    """No separate lookup_policy round trip after verifying."""
    s = open_call()
    out = s.execute_tool("verify_identity", {"date_of_birth": "1984-03-14", "zip_code": "10027"})
    assert out.startswith("verified: true") and "policy_number" in out
    assert s.policy is not None


async def test_link_and_callback_record_their_own_outcome():
    s = open_call()
    s.execute_tool("verify_identity", {"date_of_birth": "1984-03-14", "zip_code": "10027"})
    s.execute_tool("send_follow_up_link", {"kind": "renewal_link"})  # channel defaults to sms
    assert s.outcome == "renewed" and s.ended
    close(s)
    with session() as db:
        assert db.query(FollowUp).filter_by(call_id=s.ctx.call_id).one().channel == "sms"

    s = open_call("James Okafor", "missing_documents")
    s.execute_tool("schedule_callback", {"requested_time": "later"})
    assert s.outcome == "callback_scheduled" and s.ended
    close(s)
    with session() as db:
        assert db.query(Callback).filter_by(call_id=s.ctx.call_id).one().requested_time == "later"


async def test_silent_tool_call_gets_a_hold_line_at_once():
    """If the model goes straight to verify_identity, the caller hears something before the next model call."""
    from callpilot.agent.llm import Done, TextDelta, ToolCall

    class SilentThenSpeaks:
        name = "silent"

        def __init__(self):
            self.n = 0

        async def stream(self, system, messages, tools, state):
            self.n += 1
            if self.n == 1:
                yield ToolCall("t1", "verify_identity", {"date_of_birth": "1984-03-14", "zip_code": "10027"})
                yield Done("tool_use")
            else:
                yield TextDelta("You're verified.")
                yield Done("end_turn")

    s = open_call(llm=SilentThenSpeaks())
    said = [x async for x in s.respond("March 14th 1984, zip 10027")]
    assert said[0] == "Thanks, let me check that." and said[-1] == "You're verified."
    assert s.messages[-3]["content"][0] == {"type": "text", "text": "Thanks, let me check that."}


def test_timestamps_never_tie():
    from callpilot.db import utcnow

    stamps = [utcnow() for _ in range(1000)]
    assert all(a < b for a, b in zip(stamps, stamps[1:], strict=False))
