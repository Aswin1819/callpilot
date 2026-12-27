"""Regression tests for the three items deferred in the scenario pass (D17), now resolved:

1. State calling rules stricter than the default (D18): calling_rules.json + strictest-wins gate.
2. A speech engine (STT or TTS) failing mid-call (D19): Pipecat-level fault injection,
   a polite end, ``no_outcome`` with a reason, a retry, and a campaign circuit breaker.
3. Dates the agent says in the review transcript (D20): kept, except the customer's date of birth.
"""

import asyncio
import json
from datetime import date, datetime

from helpers import open_call, say, task_for
from pipecat.frames.frames import ErrorFrame, TTSAudioRawFrame
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from test_voice_and_telephony import voice_server  # noqa: F401  (pytest fixture)

from callpilot.agent import prompts
from callpilot.campaigns import service
from callpilot.compliance import calling_rules as cr
from callpilot.compliance.gates import check_can_call
from callpilot.db import Call, CallTask, Campaign, ComplianceEvent, Customer, session

# ---------------------------------------------------------------- 1. state calling rules


def _check(tz, state, utc, start=9, end=20, rules=None):
    return cr.check_window(tz, state, utc, start, end, rules)


def test_rules_file_is_marked_illustrative_and_every_state_is_sourced():
    rules = cr.load_rules()
    assert "NOT LEGAL ADVICE" in rules["_notice"] and "counsel" in rules["_notice"]
    assert rules["federal"]["start"] == "08:00" and rules["federal"]["end"] == "21:00"
    # unlisted states get the conservative default: no Sundays, no federal holidays
    assert rules["default"]["sunday"] is None and rules["default"]["holidays"] is True
    for code, rule in rules["states"].items():
        assert len(code) == 2 and rule.get("source") and rule.get("confidence"), code


def test_federal_holidays_include_observed_days():
    h26 = cr.federal_holidays(2026)
    assert date(2026, 7, 3) in h26  # 4 July 2026 is a Saturday: observed Friday 3 July
    assert date(2026, 11, 26) in h26  # Thanksgiving, 4th Thursday
    assert date(2026, 1, 19) in h26 and date(2026, 5, 25) in h26  # MLK Day, Memorial Day
    assert date(2027, 12, 31) in cr.federal_holidays(2027)  # 1 Jan 2028 is a Saturday


def test_texas_sunday_starts_at_noon():
    # Sunday 27 Dec 2026 in Chicago time (UTC-6)
    assert not _check("America/Chicago", "TX", datetime(2026, 12, 27, 17, 30)).allowed  # 11:30
    assert _check("America/Chicago", "TX", datetime(2026, 12, 27, 18, 30)).allowed  # 12:30


def test_rhode_island_saturday_window_is_shorter():
    # Saturday 5 Dec 2026, New York time (UTC-5): RI allows 10:00-17:00 on Saturdays
    assert _check("America/New_York", "RI", datetime(2026, 12, 5, 21, 30)).allowed  # 16:30
    d = _check("America/New_York", "RI", datetime(2026, 12, 5, 22, 30))  # 17:30
    assert not d.allowed and "10:00-17:00" in d.reason


def test_local_sunday_counts_even_when_it_is_already_monday_in_utc():
    utc = datetime(2026, 12, 28, 1, 30)  # Monday in UTC, Sunday 19:30 in Chicago
    assert _check("America/Chicago", "TX", utc).allowed  # Texas allows Sunday afternoons
    d = _check("America/Chicago", "AL", utc)
    assert not d.allowed and "Sunday" in d.reason  # Alabama: no Sunday calls at all


def test_spring_forward_moves_the_window_by_an_hour_in_utc():
    # 13:30 UTC is 08:30 EST before 8 March 2026 and 09:30 EDT after it
    assert not _check("America/New_York", "NY", datetime(2026, 3, 6, 13, 30)).allowed
    assert _check("America/New_York", "NY", datetime(2026, 3, 9, 13, 30)).allowed


def test_fall_back_moves_the_window_back():
    # 13:30 UTC is 09:30 EDT on Fri 30 Oct and 08:30 EST on Mon 2 Nov 2026
    assert _check("America/New_York", "NY", datetime(2026, 10, 30, 13, 30)).allowed
    assert not _check("America/New_York", "NY", datetime(2026, 11, 2, 13, 30)).allowed


def test_arizona_has_no_daylight_saving():
    # July: Phoenix stays UTC-7 while Denver is UTC-6
    assert not _check("America/Phoenix", "AZ", datetime(2026, 7, 1, 15, 30)).allowed  # 08:30 MST
    assert _check("America/Denver", "CO", datetime(2026, 7, 1, 15, 30)).allowed  # 09:30 MDT


def test_strictest_rule_wins():
    tue = datetime(2026, 12, 1, 15, 30)  # Tue 09:30 in Chicago
    assert not _check("America/Chicago", "KY", tue).allowed  # Kentucky starts at 10:00
    assert _check("America/Chicago", "IL", tue).allowed
    # Texas allows until 21:00, but the company window ends at 20:00
    assert not _check("America/Chicago", "TX", datetime(2026, 12, 2, 2, 30)).allowed  # Tue 20:30
    # Pennsylvania ends at 19:00
    assert not _check("America/New_York", "PA", datetime(2026, 12, 2, 0, 30)).allowed  # Tue 19:30


def test_federal_floor_applies_even_if_company_and_state_allow_more():
    rules = {**cr.load_rules(), "states": {"ZZ": {"start": "06:00", "end": "23:00", "holidays": False}}}
    tue = datetime(2026, 12, 1, 13, 30)  # Tue 07:30 in Chicago
    assert not _check("America/Chicago", "ZZ", tue, start=6, end=23, rules=rules).allowed
    assert not _check("America/Chicago", "ZZ", datetime(2026, 12, 2, 3, 30), 6, 23, rules).allowed  # 21:30
    assert _check("America/Chicago", "ZZ", datetime(2026, 12, 2, 2, 30), 6, 23, rules).allowed  # 20:30


def test_holiday_blocks_states_that_ban_them_but_not_texas():
    thanksgiving = datetime(2026, 11, 26, 17, 0)  # Thu 11:00 in Chicago
    d = _check("America/Chicago", "FL", thanksgiving)
    assert not d.allowed and "holiday" in d.reason
    assert _check("America/Chicago", "TX", thanksgiving).allowed


def test_gate_uses_the_customers_state():
    with session() as s:
        t = s.query(CallTask).first()
        cust = s.get(Customer, t.customer_id)
        cust.state, cust.timezone = "FL", "America/New_York"
        sunday_noon = datetime(2026, 12, 27, 17, 0)
        d = check_can_call(s, t, now_utc=sunday_noon)
        assert d.rule == "outside_hours" and "Sunday" in d.reason
        cust.state, cust.timezone = "TX", "America/Chicago"
        assert check_can_call(s, t, now_utc=datetime(2026, 12, 27, 19, 0)).allowed  # Sun 13:00 in Texas


# ---------------------------------------------------------------- 2. speech engine fails mid-call
#
# Faults are injected at Pipecat level: the services below are real Pipecat STT/TTS services that
# report errors the way faster-whisper, Piper or a cloud provider do (an ErrorFrame from run_*).
# They run inside the real pipeline (transport, VAD, brain, output, recorder) over a real websocket.


class FailingTTS(TTSService):
    """Speaks the first `ok_sentences` sentences (silence), then every request fails."""

    def __init__(self, ok_sentences: int = 1, **kwargs):
        super().__init__(push_start_frame=True, push_stop_frames=True, **kwargs)
        self.ok = ok_sentences

    async def run_tts(self, text, context_id):
        if self.ok <= 0:
            yield ErrorFrame(error="Piper: voice model crashed")
            return
        self.ok -= 1
        rate = self.sample_rate or 16000
        for _ in range(10):
            yield TTSAudioRawFrame(
                audio=b"\x00\x00" * (rate // 50), sample_rate=rate, num_channels=1, context_id=context_id
            )


class FailingSTT(STTService):
    """Fails on audio: always, or only on the first chunk (a transient glitch)."""

    def __init__(self, once: bool = False, **kwargs):
        super().__init__(**kwargs)
        self.once, self.failed = once, 0

    async def run_stt(self, audio):
        if self.once and self.failed:
            return
        self.failed += 1
        yield ErrorFrame(error="faster-whisper: transcription failed")


async def _call(port, task_id, lines, audio_chunks=0):
    import websockets

    events = []
    async with websockets.connect(f"ws://127.0.0.1:{port}/ws/call/{task_id}?enforce_hours=false") as ws:

        async def reader():
            async for msg in ws:
                if not isinstance(msg, bytes):
                    events.append(json.loads(msg))

        r = asyncio.create_task(reader())
        await asyncio.sleep(1.0)
        for _ in range(audio_chunks):  # 20 ms of silence each: reaches the STT as InputAudioRawFrames
            await ws.send(b"\x00\x00" * 320)
            await asyncio.sleep(0.02)
        if audio_chunks:
            await asyncio.sleep(1.0)
        for line in lines:
            await ws.send(json.dumps({"type": "user_text", "text": line}))
            await asyncio.sleep(1.5)
        try:
            await asyncio.wait_for(r, 20)
        except TimeoutError:
            r.cancel()
    await asyncio.sleep(0.5)
    return events


def _last_call():
    with session() as s:
        c = s.query(Call).order_by(Call.id.desc()).first()
        kinds = [e.kind for e in s.query(ComplianceEvent).filter_by(call_id=c.id)]
        return c.outcome, c.outcome_notes, (c.metrics or {}).get("engine_failure"), c.task.status, kinds


async def test_tts_crash_mid_call_ends_as_no_outcome_and_is_retried(voice_server, monkeypatch):  # noqa: F811
    monkeypatch.setattr("callpilot.voice.pipeline.make_tts", lambda s: FailingTTS(ok_sentences=1))
    tid = task_for("Maria Delgado", "renewal_reminder")
    events = await _call(voice_server, tid, ["Yes, this is Maria."])
    assert "ended" in [e["type"] for e in events]
    outcome, notes, failure, status, kinds = _last_call()
    assert outcome == "no_outcome" and "Text-to-speech" in notes and failure == "tts"
    assert status == "queued"  # retried later
    assert "engine_failure" in kinds


async def test_stt_that_keeps_failing_ends_the_call_politely(voice_server, monkeypatch):  # noqa: F811
    monkeypatch.setattr("callpilot.voice.pipeline.make_stt", lambda s: FailingSTT())
    tid = task_for("Maria Delgado", "renewal_reminder")
    events = await _call(voice_server, tid, [], audio_chunks=5)
    said = [e["text"] for e in events if e.get("type") == "transcript" and e.get("speaker") == "agent"]
    assert prompts.say_again_line() in said and prompts.engine_goodbye_line() in said
    outcome, notes, failure, status, kinds = _last_call()
    assert outcome == "no_outcome" and "Speech-to-text" in notes and failure == "stt" and status == "queued"
    assert "engine_error" in kinds and "engine_failure" in kinds


async def test_one_stt_glitch_only_asks_the_customer_to_repeat(voice_server, monkeypatch):  # noqa: F811
    monkeypatch.setattr("callpilot.voice.pipeline.make_stt", lambda s: FailingSTT(once=True))
    tid = task_for("Maria Delgado", "renewal_reminder")
    await _call(
        voice_server,
        tid,
        ["Yes, this is Maria.", "March 14th, 1984, zip 10027.", "Yes please text me the link."],
        audio_chunks=3,
    )
    outcome, _notes, failure, _status, kinds = _last_call()
    assert outcome == "renewed" and failure is None
    assert "engine_error" in kinds and "engine_failure" not in kinds


async def test_engine_that_fails_to_load_closes_the_attempt(voice_server, monkeypatch):  # noqa: F811
    def broken(_s):
        raise RuntimeError("whisper model file missing")

    monkeypatch.setattr("callpilot.voice.pipeline.make_stt", broken)
    tid = task_for("Maria Delgado", "renewal_reminder")
    events = await _call(voice_server, tid, [])
    assert any(e["type"] == "error" for e in events)
    outcome, notes, failure, status, kinds = _last_call()
    assert outcome == "no_outcome" and failure == "startup" and status == "queued"
    assert "engine_failure" in kinds


async def test_first_stt_error_asks_to_repeat_second_ends_call():
    s = open_call()
    assert s.on_engine_failure("stt", "RuntimeError") == prompts.say_again_line()
    assert not s.ended
    await say(s, "Yes, this is Maria.")
    assert s.on_engine_failure("stt", "RuntimeError") == prompts.engine_goodbye_line()
    assert s.ended and s.outcome == "no_outcome" and s.engine_failure == "stt"
    assert s.on_engine_failure("tts", "x") is None  # already over: nothing more is said


def _running_campaign_with_calls(n: int) -> tuple[int, list[int]]:
    """A running campaign and n started calls for n different customers."""
    with session() as s:  # the seeded campaign with the most queued customers
        camps = s.query(Campaign).all()
        camp = max(camps, key=lambda c: len({t.customer_id for t in c.tasks if t.status == "queued"}))
        camp.status = "running"
        cid = camp.id
        tids = [t.id for t in sorted(camp.tasks, key=lambda t: t.id) if t.status == "queued"]
    calls = []
    for tid in tids:
        r = service.start_call(tid, "browser", enforce_hours=False)
        if r.call_id:
            calls.append(r.call_id)
        if len(calls) == n:
            break
    assert len(calls) == n, "seed should give enough premium_due customers"
    return cid, calls


def test_circuit_breaker_pauses_campaign_after_three_engine_failures():
    cid, calls = _running_campaign_with_calls(3)
    for call_id in calls:
        service.finish_call(call_id, "no_outcome", "Text-to-speech engine failed mid-call.", {"engine_failure": "tts"})
    with session() as s:
        assert s.get(Campaign, cid).status == "paused"
        ev = s.query(ComplianceEvent).filter_by(kind="campaign_paused_engine_failure").one()
        assert "last 3 calls" in ev.detail and "tts" in ev.detail
        t = s.query(CallTask).filter_by(campaign_id=cid, status="queued").first()
        assert t is None or check_can_call(s, t, enforce_hours=False).rule == "campaign_inactive"
    assert service.next_task(cid, enforce_hours=False) is None


def test_one_good_call_resets_the_breaker():
    cid, calls = _running_campaign_with_calls(3)
    service.finish_call(calls[0], "no_outcome", "TTS failed", {"engine_failure": "tts"})
    service.finish_call(calls[1], "no_outcome", "dropped", {"ttfa_ms": []})
    service.finish_call(calls[2], "no_outcome", "TTS failed", {"engine_failure": "tts"})
    with session() as s:
        assert s.get(Campaign, cid).status == "running"


# ---------------------------------------------------------------- 3. dates in the review transcript


def _stored(call_id: int) -> dict[str, list[str]]:
    from callpilot.db import Turn

    with session() as s:
        out: dict[str, list[str]] = {"agent": [], "customer": []}
        for t in s.query(Turn).filter_by(call_id=call_id).order_by(Turn.idx):
            out[t.speaker].append(t.text)
        return out


async def test_agent_business_dates_are_kept_for_review_but_dob_is_masked():
    s = open_call()  # Maria, date of birth 14 March 1984
    await say(s, "Yes, this is Maria. My date of birth is March 14th, 1984 and the zip is 10027.")
    s.store.add_turn("agent", "Thanks. Your renewal is due January 1st, and the new premium starts 1/1/2027.")
    s.store.add_turn("agent", "Just to confirm, I have your birthday as the fourteenth of March, 1984.")
    t = _stored(s.ctx.call_id)
    assert "January 1st" in t["agent"][-2] and "1/1/2027" in t["agent"][-2]  # reviewer can check the date quoted
    assert "March" not in t["agent"][-1] and "1984" not in t["agent"][-1]  # the verification secret never is
    assert all("March 14" not in x and "1984" not in x for x in t["customer"])  # customers: every date masked


async def test_interrupted_agent_turn_uses_the_same_date_rule():
    s = open_call()
    tid, _ = s.store.add_turn("agent", "Your payment is due January 1st and")
    s.store.mark_turn_interrupted(tid, "Your payment is due January 1st and March 14th")
    from callpilot.db import Turn

    with session() as db:
        text = db.get(Turn, tid).text
    assert "January 1st" in text and "March 14th" not in text and text.endswith("[interrupted]")


async def test_audit_still_catches_a_date_said_before_verification():
    from callpilot.compliance.audit import audit_call

    s = open_call()
    s.store.add_turn("agent", "Your payment is due January 1st.")  # unmasked now, before verification
    service.finish_call(s.ctx.call_id, "no_outcome", None)
    rules = [r for r, _ in audit_call(s.ctx.call_id).violations]
    assert "R4_no_detail_before_verification" in rules


def test_day_before_month_dates_are_masked_for_customers():
    from callpilot.compliance.redact import redact_text

    assert "March" not in redact_text("it's the fourteenth of March, nineteen eighty-four")
    assert "14th" not in redact_text("the 14th of March")
