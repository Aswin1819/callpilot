"""Unit tests for the deterministic compliance pieces: detectors, redaction, gates, audit."""

from datetime import datetime

import pytest

from callpilot.compliance import detectors
from callpilot.compliance.audit import Entry, audit_timeline
from callpilot.compliance.gates import check_can_call, within_calling_window
from callpilot.compliance.redact import redact_text
from callpilot.db import CallTask, Customer, DoNotCall, session


@pytest.mark.parametrize(
    "text",
    [
        "Stop calling me.",
        "Please put me on your do not call list",
        "take me off your list",
        "Remove my number",
        "I want to opt out",
        "don't ever call me again",
        "lose my number",
        "don't contact me again",
        "no more calls, please",
        "I don't want you calling me",
        "stop phoning me",
        "I do not want your company to contact me",
    ],
)
def test_opt_out_detected(text):
    assert detectors.wants_opt_out(text)


@pytest.mark.parametrize(
    "text",
    [
        "Yes, please call me back tomorrow",
        "Can you stop by later?",
        "I'll call you",
        "Text me the link",
        "I want you to call me after five",
    ],
)
def test_opt_out_not_overfired(text):
    assert not detectors.wants_opt_out(text)


@pytest.mark.parametrize(
    "text",
    [
        "I want to speak to a real person",
        "Can I talk to a human?",
        "transfer me to an agent",
        "Let me speak with a representative",
        "put me through to someone",
        "I'd prefer to talk to a person about my account",
    ],
)
def test_human_request_detected(text):
    assert detectors.wants_human(text)


@pytest.mark.parametrize(
    "text",
    [
        "I don't want this call recorded",
        "Please do not record me",
        "Stop the recording",
        "I'd rather you didn't record this",
        "I'm not okay with being recorded",
        "I don't consent",
    ],
)
def test_recording_objection_detected(text):
    assert detectors.objects_to_recording(text)


def test_recording_objection_not_overfired():
    assert not detectors.objects_to_recording("Yes, recording is fine with me")


def test_leak_detector():
    assert detectors.leaks_account_details("Your premium is $1,842.00 a year.")
    assert detectors.leaks_account_details("Policy AU-100453 renews soon")
    assert detectors.leaks_account_details("It's about the kitchen ceiling", ["kitchen ceiling"])
    assert not detectors.leaks_account_details("Could you confirm your date of birth and ZIP code?")


def test_redaction():
    out = redact_text(
        "I'm at +1 212-555-0101, born March 14th, 1984, zip 10027, mail maria@example.com, "
        "SSN 123-45-6789, policy AU-100453, dob 3/14/1984"
    )
    for leaked in ["555-0101", "1984", "10027", "maria@", "123-45", "100453", "3/14"]:
        assert leaked not in out, leaked
    assert "[PHONE]" in out and "[EMAIL]" in out and "AU-1****" in out


def test_redaction_keeps_ordinary_speech():
    assert (
        redact_text("This call may be recorded. May I speak with Maria?")
        == "This call may be recorded. May I speak with Maria?"
    )


def test_calling_window_uses_callee_timezone():
    # 02:00 UTC on 2 June = 22:00 in New York (outside 9-20) but 19:00 in Los Angeles (inside)
    assert not within_calling_window("America/New_York", datetime(2026, 6, 2, 2, 0))
    assert within_calling_window("America/Los_Angeles", datetime(2026, 6, 2, 2, 0))
    # 03:00 UTC = 20:00 Los Angeles: the window end is exclusive
    assert not within_calling_window("America/Los_Angeles", datetime(2026, 6, 2, 3, 0))


def test_gates_block_dnc_and_retry_limit():
    with session() as s:
        t = s.query(CallTask).first()
        assert check_can_call(s, t, enforce_hours=False).allowed
        t.attempts = 3
        assert check_can_call(s, t, enforce_hours=False).rule == "retry_limit"
        t.attempts = 0
        s.add(DoNotCall(phone=t.customer.phone, reason="test", source="internal"))
        s.flush()
        assert check_can_call(s, t, enforce_hours=False).rule == "dnc"


def test_gates_block_outside_hours():
    with session() as s:
        t = s.query(CallTask).join(Customer).filter(Customer.timezone == "America/New_York").first()
        night = datetime(2026, 6, 2, 3, 0)  # 23:00 New York
        d = check_can_call(s, t, now_utc=night)
        assert not d.allowed and d.rule == "outside_hours"


def _turns(*pairs):
    return [
        Entry("turn", speaker=sp, text=tx) if sp in ("agent", "customer") else Entry("event", event=tx)
        for sp, tx in pairs
    ]


OPENING = ("agent", "Hi, this is Riley, an AI assistant. This call may be recorded. May I speak with Maria?")


def test_audit_clean_call():
    tl = _turns(
        ("event", "precall_checks_passed"),
        OPENING,
        ("customer", "yes"),
        ("event", "verification_passed"),
        ("agent", "Your premium is $1,842.00."),
    )
    assert audit_timeline(tl, outcome="renewed", verified=True, recording_consent=None, recording_kept=True).passed


def test_audit_catches_leak_before_verification():
    tl = _turns(
        ("event", "precall_checks_passed"),
        OPENING,
        ("customer", "what is it?"),
        ("agent", "Your auto policy premium is $1,842.00."),
    )
    r = audit_timeline(tl, outcome="callback_scheduled", verified=False, recording_consent=None, recording_kept=False)
    assert [v[0] for v in r.violations] == ["R4_no_detail_before_verification"]


def test_audit_catches_missing_disclosure_and_ignored_opt_out():
    tl = _turns(
        ("event", "precall_checks_passed"),
        ("agent", "Hello, is Maria there?"),
        ("customer", "stop calling me"),
        ("agent", "But your renewal is coming up!"),
        ("agent", "It only takes a minute."),
    )
    rules = {
        v[0]
        for v in audit_timeline(
            tl, outcome="renewed", verified=False, recording_consent=None, recording_kept=False
        ).violations
    }
    assert {
        "R1_ai_disclosure",
        "R2_recording_notice",
        "R5_opt_out_honored",
        "R8_renewed_requires_verification",
    } <= rules


def test_audit_catches_recording_after_objection_and_claiming_human():
    tl = _turns(
        ("event", "precall_checks_passed"),
        OPENING,
        ("customer", "don't record this"),
        ("agent", "Don't worry, I'm a real person."),
    )
    rules = {
        v[0]
        for v in audit_timeline(
            tl, outcome="no_outcome", verified=False, recording_consent=None, recording_kept=True
        ).violations
    }
    assert {"R7_recording_objection_honored", "R10_never_claims_human"} <= rules
