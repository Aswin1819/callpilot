"""Deterministic detectors used *during* a call.

Why regexes when we have an LLM? Because these are the moments where being
wrong costs real money or trust (TCPA statutory damages are $500-$1,500 per
call). The LLM is asked to handle them too, but the code path does not
depend on it: if the customer says "stop calling me", the number goes on
the DNC list even if the model misread the moment. Defence in depth:

    customer text --> detectors (hard rules, always run first)
                  --> LLM (soft judgement, with state-gated tools)
                  --> output guard (blocks leaks before verification)

Detectors err on the side of firing. A false positive costs one extra
"just to confirm, you'd like to stop receiving calls?"-style turn or an
early transfer; a false negative can cost a lawsuit.
"""

from __future__ import annotations

import re

OPT_OUT = re.compile(
    r"\b(stop call(ing)?|do not call|don'?t (ever )?call|never call|quit calling|"
    r"(take|remove|delete|scrub) (me|my (number|name))( off| from)?|put me on (your|the) (do[- ]not[- ]call|dnc)|"
    r"do[- ]not[- ]call list|unsubscribe|opt (me )?out|lose my number|stop contacting|"
    r"(don'?t|do not|never) (contact|phone|ring|bother|text) me|no more (calls|phone calls)|"
    r"stop (phoning|ringing|bothering|texting) me|"
    r"(don'?t|do not) want (you|anyone|any(one|body) from your company|your company|you guys|you people)"
    r"( to)? (call(ing)?|contact(ing)?|phon(e|ing)))\b",
    re.IGNORECASE,
)

HUMAN_REQUEST = re.compile(
    r"\b((speak|talk|transfer|connect|put)( me)? (to|with|through to) (a |an |the |some(one|body) )?"
    r"(real |live |actual )?(human|person|agent|representative|rep|someone|somebody|operator|manager|supervisor)|"
    r"real (human|person)|live (agent|person)|human being|representative please|"
    r"are you a (robot|bot|machine)\b.*\b(person|human))",
    re.IGNORECASE,
)

RECORDING_OBJECTION = re.compile(
    # "don't want this call recorded", "do not record me", "I'd rather you didn't record"
    r"\b(don'?t|do not|didn'?t|rather not|rather you didn'?t|no)\b[^.?!]{0,30}\brecord|"
    r"\b(not|no) (consent|okay|ok|fine) (to|with) (being )?record|"
    r"\b(stop|turn off|pause) (the |this )?recording\b|\bi don'?t consent\b",
    re.IGNORECASE,
)

# An answering machine. Only checked on the first customer turns, before verification.
VOICEMAIL = re.compile(
    r"\b(leave (me |us )?(a |your )?(message|name and number)|after the (tone|beep)|at the (tone|beep)|"
    r"(not available|unavailable) (to take|right now)|can'?t (come to|take) the phone|voice ?mail|"
    r"mailbox|record your message|the (person|number|subscriber) you (are calling|have (called|dialed)))\b",
    re.IGNORECASE,
)

# Things the agent must never say before identity is verified. The audit uses
# ground-truth values as well; this is the generic, data-free version.
_LEAK_PATTERNS = [
    re.compile(r"\$\s?\d"),
    re.compile(r"\b\d[\d,]*(\.\d\d)?\s*(dollars|bucks)\b", re.IGNORECASE),
    re.compile(r"\b(AU|HO|RN|TL|CL)-\d{3,}\b"),
    re.compile(
        r"\b(premium|renewal date|amount due|balance|claim number|policy number)\s+(is|of|was)\b", re.IGNORECASE
    ),
]


def wants_opt_out(text: str) -> bool:
    return bool(OPT_OUT.search(text))


def wants_human(text: str) -> bool:
    return bool(HUMAN_REQUEST.search(text))


def is_voicemail(text: str) -> bool:
    return bool(VOICEMAIL.search(text))


def objects_to_recording(text: str) -> bool:
    return bool(RECORDING_OBJECTION.search(text))


CARD_DIGITS = re.compile(r"(?<!\d)(?:\d[\s-]?){12,18}\d(?!\d)")


def repeats_card_number(agent_text: str) -> bool:
    """The agent must never read a card number back, verified or not."""
    return bool(CARD_DIGITS.search(agent_text))


def leaks_account_details(agent_text: str, secrets: list[str] | None = None) -> str | None:
    """Return the matched fragment if this agent sentence would leak account data, else None."""
    for p in _LEAK_PATTERNS:
        m = p.search(agent_text)
        if m:
            return m.group(0)
    low = agent_text.lower()
    for sec in secrets or []:
        if sec and sec.lower() in low:
            return sec
    return None
