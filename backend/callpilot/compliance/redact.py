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

Who spoke matters for dates only (DECISIONS.md D20):
  * customer turns: every date is masked (they say their date of birth to verify)
  * agent turns: business dates the agent reads from the policy ("due January 1st",
    "renews on 3/14/2027") are KEPT, so a reviewer can check the agent quoted the
    right date. The customer's own date of birth (day + month, either order) and
    birth year are still masked, and if the date of birth is unknown every date is.

This is deliberately regex-based: predictable, fast, testable. An NER model
would catch more (names, street addresses) and is listed as an exercise in
LEARNING.md. Names are NOT redacted: the agent says the customer's name and
reviewers need it to follow the call.
"""

from __future__ import annotations

import re
from datetime import date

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
    (
        "date_spoken_dm",  # "the 14th of March", "fourteenth of March, 1984"
        re.compile(
            rf"\b(?:the\s+)?{_ORD}\s+of\s+{_MONTHS}\b(?:,?\s+(?:\d{{4}}|nineteen[\w\s-]{{3,20}}|two thousand[\w\s-]{{0,20}}))?",
            re.IGNORECASE,
        ),
        "[DATE]",
    ),
    ("year", re.compile(r"\b(?:19|20)\d{2}\b"), "[YEAR]"),
    ("zip_spaced", re.compile(r"\b\d(?:[ -]\d){4}\b"), "[NUM5]"),
    ("zip", re.compile(r"\b\d{5}(?:-\d{4})?\b"), "[NUM5]"),
    ("policy_number", re.compile(r"\b(AU|HO|RN|TL|CL)-(\d)\d{3,}\b"), r"\1-\2****"),
]


_DATE_PATTERNS = {"date_numeric", "date_spoken", "date_spoken_dm", "year"}
_MONTH_NUM = {
    m: i
    for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)
}
_ORD_WORDS = {
    w: i
    for i, w in enumerate(
        "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth "
        "fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split(),
        start=1,
    )
}
_ORD_WORDS["thirtieth"] = 30


def _day_from_words(s: str) -> int | None:
    s = s.lower().replace("-", " ")
    if m := re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\b", s):
        return int(m.group(1))
    if m := re.search(r"\b(twenty|thirty) (\w+)", s):
        return (20 if m.group(1) == "twenty" else 30) + _ORD_WORDS.get(m.group(2), 0)
    for w, n in _ORD_WORDS.items():
        if re.search(rf"\b{w}\b", s):
            return n
    return None


def _month_days(match: str) -> set[tuple[int, int]]:
    """Possible (month, day) readings of a matched date, to compare with a date of birth."""
    m = re.match(r"\s*(\d{1,4})[/-](\d{1,2})[/-](\d{1,4})", match)
    if m:
        a, b, c = (int(x) for x in m.groups())
        return {(b, c)} if len(m.group(1)) == 4 else {(a, b), (b, a)}
    mm = re.search(_MONTHS, match, re.IGNORECASE)
    if not mm:
        return set()
    mon = _MONTH_NUM.get(mm.group(0).lower()[:3])
    rest = match[: mm.start()] + " " + match[mm.end() :]  # the day, plus maybe a year
    rest = re.sub(r",?\s+(?:of\s+)?(?:\d{4}|nineteen.*|two thousand.*)$", "", rest, flags=re.IGNORECASE)
    day = _day_from_words(rest)
    return {(mon, day)} if mon and day else set()


def _agent_date_sub(dob: date | None):
    def sub(m: re.Match) -> str:
        text = m.group(0)
        if dob is None:
            return "[YEAR]" if re.fullmatch(r"(?:19|20)\d{2}", text) else "[DATE]"
        if re.fullmatch(r"(?:19|20)\d{2}", text):
            return "[YEAR]" if int(text) == dob.year else text
        if (dob.month, dob.day) in _month_days(text) or str(dob.year) in text:
            return "[DATE]"
        return text

    return sub


def redact(text: str, speaker: str = "customer", dob: date | None = None) -> tuple[str, list[str]]:
    """Return (redacted_text, list_of_pattern_names_that_fired).

    speaker="agent" keeps business dates and masks only the customer's date of birth (see the
    module docstring); anything else masks every date.
    """
    fired: list[str] = []
    out = text
    for name, pattern, repl in PATTERNS:
        if speaker == "agent" and name in _DATE_PATTERNS:
            new = pattern.sub(_agent_date_sub(dob), out)
        else:
            new = pattern.sub(repl, out)
        if new != out:
            fired.append(name)
            out = new
    return out, fired


def has_date(text: str) -> bool:
    """True if the text says a date, masked or not (the audit's 'no details before verification' rule)."""
    if "[DATE]" in text:
        return True
    return any(p.search(text) for name, p, _ in PATTERNS if name in ("date_numeric", "date_spoken", "date_spoken_dm"))


def redact_text(text: str) -> str:
    return redact(text)[0]
