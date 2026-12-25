"""Twilio adapter - written and unit-tested, but it never dials.

How a real deployment would place a call:

  1. ``build_outbound_call_request`` -> POST /2010-04-01/Accounts/{sid}/Calls.json
     with To/From, a TwiML URL, status callbacks and answering-machine detection.
  2. Twilio calls our ``/twilio/voice`` webhook; ``twiml_connect_stream`` answers
     with <Connect><Stream url="wss://.../twilio/media"> so call audio flows over a
     websocket.
  3. ``/twilio/media`` (voice/server.py) runs the *same* Pipecat pipeline as the
     browser, with Pipecat's TwilioFrameSerializer (8 kHz mu-law <-> 16 kHz PCM).
  4. Status callbacks (no-answer, busy, failed) map to retry decisions via
     ``map_call_status``.

What this module refuses to do: send step 1. ``place_call`` builds and
returns the request, logs it, and raises ``RealCallsDisabled``. There is no
code path that sends an HTTP request to Twilio. That is a product decision
(see DECISIONS.md, D7): this is a portfolio project, and real outbound calls
need consent records, a registered caller ID and a lawyer's review.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from twilio.request_validator import RequestValidator
from twilio.twiml.voice_response import Connect, VoiceResponse

from ..config import get_settings

FICTIONAL = re.compile(r"^\+1\d{3}55501\d{2}$")  # 555-0100..0199, reserved for fiction


class RealCallsDisabled(RuntimeError):
    def __init__(self, message: str, request: OutboundCallRequest | None = None):
        super().__init__(message)
        self.request = request  # what would have been sent, for inspection


@dataclass
class OutboundCallRequest:
    url: str
    data: dict


def build_outbound_call_request(to_number: str, task_id: int) -> OutboundCallRequest:
    s = get_settings()
    base = s.public_base_url.rstrip("/")
    return OutboundCallRequest(
        url=f"https://api.twilio.com/2010-04-01/Accounts/{s.twilio_account_sid or 'ACxxxxxxxx'}/Calls.json",
        data={
            "To": to_number,
            "From": s.twilio_from_number or "+15005550006",  # Twilio's documented magic test number
            "Url": f"{base}/twilio/voice?task_id={task_id}",
            "StatusCallback": f"{base}/twilio/status?task_id={task_id}",
            "StatusCallbackEvent": ["initiated", "ringing", "answered", "completed"],
            # Voicemail: hang up rather than leave details on a machine (privacy).
            "MachineDetection": "Enable",
            "Timeout": 25,
        },
    )


def place_call(to_number: str, task_id: int) -> OutboundCallRequest:
    """Build the request a real dialer would send, then refuse to send it."""
    req = build_outbound_call_request(to_number, task_id)
    reason = (
        "CallPilot never places real phone calls. The request was built for inspection only. "
        "Use the browser call page (web /call) or the simulated callee harness."
    )
    if not FICTIONAL.match(to_number):
        reason += " Also: this is not a fictional 555-01xx number."
    raise RealCallsDisabled(reason, req)


def twiml_connect_stream(ws_url: str, task_id: int) -> str:
    """TwiML that connects the answered call's audio to our websocket."""
    resp = VoiceResponse()
    connect = Connect()
    stream = connect.stream(url=ws_url)
    stream.parameter(name="task_id", value=str(task_id))
    resp.append(connect)
    return str(resp)


def validate_signature(url: str, params: dict, signature: str, auth_token: str | None = None) -> bool:
    """Reject webhook requests that did not come from Twilio (X-Twilio-Signature)."""
    token = auth_token or get_settings().twilio_auth_token
    if not token:
        return False
    return RequestValidator(token).validate(url, params, signature)


def map_call_status(status: str, answered_by: str | None = None) -> str:
    """Twilio CallStatus (+ AnsweredBy) -> what the queue should do next."""
    if answered_by and answered_by.startswith("machine"):
        return "retry_later"  # never leave policy details on voicemail
    return {
        "completed": "done",
        "busy": "retry_later",
        "no-answer": "retry_later",
        "failed": "give_up",
        "canceled": "give_up",
    }.get(status, "in_progress")


def parse_media_start(message: dict) -> dict:
    """Pull the identifiers out of Twilio's websocket 'start' event."""
    start = message.get("start", {})
    return {
        "stream_sid": start.get("streamSid") or message.get("streamSid"),
        "call_sid": start.get("callSid"),
        "task_id": int(start.get("customParameters", {}).get("task_id", 0)) or None,
    }
