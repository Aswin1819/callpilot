"""PII redaction for anything written to logs, transcripts or eval reports.

Rule of thumb: the database keeps the *business record* (who was called,
which policy, the outcome) but transcripts and logs never keep raw personal
identifiers. Redaction runs before a turn is stored, so the unredacted text
only ever exists in memory during the call.

What is masked, and why:
  * phone numbers, emails, SSNs, card numbers  -> obvious direct identifiers
  * dates (numeric and spoken, e.g. "March 14th, 1984") -> date of birth is a
    verification secret; if it leaked into logs anyone could pass verification
  * 5-digit numbers -> ZIP codes are the other verification secret
  * policy / claim numbers -> partially masked (keep prefix for debugging)

This is deliberately regex-based: predictable, fast, testable. An NER model
would catch more (names, street addresses) and is listed as an exercise in
LEARNING.md. Names are NOT redacted: the agent says the customer's name and
reviewers need it to follow the call.
"""

from __future__ import annotations

import re

_MONTHS = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_ORD = (
    r"(?:\d{1,2}(?:st|nd|rd|th)?|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
    r"eleventh|twelfth|thirteenth|fourteenth|fifteenth|sixteenth|seventeenth|eighteenth|nineteenth|"
    r"twentieth|twenty[- ]\w+|thirtieth|thirty[- ]first)"
)

PATTERNS: list[tuple[str, re.Pattern, str]] = [
    ("email", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[EMAIL]"),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[SSN]"),
    ("card", re.compile(r"\b(?:\d[ -]?){13,16}\b"), "[CARD]"),
    ("phone", re.compile(r"(?:\+?1[ .-]?)?\(?\b\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}\b"), "[PHONE]"),
    ("date_numeric", re.compile(r"\b\d{1,4}[/-]\d{1,2}[/-]\d{1,4}\b"), "[DATE]"),
    (
        "date_spoken",
        re.compile(
            rf"\b{_MONTHS}\.?\s+(?:the\s+)?{_ORD}(?:,?\s+(?:of\s+)?(?:\d{{4}}|nineteen[\w\s-]{{3,20}}|two thousand[\w\s-]{{0,20}}))?",
            re.IGNORECASE,
        ),
        "[DATE]",
    ),
    ("year", re.compile(r"\b(?:19|20)\d{2}\b"), "[YEAR]"),
    ("zip_spaced", re.compile(r"\b\d(?:[ -]\d){4}\b"), "[NUM5]"),
    ("zip", re.compile(r"\b\d{5}(?:-\d{4})?\b"), "[NUM5]"),
    ("policy_number", re.compile(r"\b(AU|HO|RN|TL|CL)-(\d)\d{3,}\b"), r"\1-\2****"),
]


def redact(text: str) -> tuple[str, list[str]]:
    """Return (redacted_text, list_of_pattern_names_that_fired)."""
    fired: list[str] = []
    out = text
    for name, pattern, repl in PATTERNS:
        new = pattern.sub(repl, out)
        if new != out:
            fired.append(name)
            out = new
    return out, fired


def redact_text(text: str) -> str:
    return redact(text)[0]
