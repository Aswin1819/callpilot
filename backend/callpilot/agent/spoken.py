"""Turn how people *say* dates and ZIP codes into canonical values.

Speech-to-text output is messy: "March 14th, 1984", "3/14/84",
"one zero zero two seven", "1-0-0-2-7". The verify_identity tool always
normalises with these helpers before comparing, so verification does not
depend on how the LLM chose to format its arguments.
"""

from __future__ import annotations

import re
from datetime import date

MONTHS = {
    m: i
    for i, m in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        start=1,
    )
}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9

UNITS = {
    "zero": 0,
    "oh": 0,
    "o": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
}
ORDINALS = {
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
    "sixth": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
    "eleventh": 11,
    "twelfth": 12,
    "thirteenth": 13,
    "fourteenth": 14,
    "fifteenth": 15,
    "sixteenth": 16,
    "seventeenth": 17,
    "eighteenth": 18,
    "nineteenth": 19,
    "twentieth": 20,
    "thirtieth": 30,
}
TEENS = {
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


def _words_to_digits(text: str) -> str:
    """'one zero zero two seven' -> '1 0 0 2 7' (single digit words only)."""
    return re.sub(
        r"\b(zero|oh|one|two|three|four|five|six|seven|eight|nine)\b",
        lambda m: str(UNITS[m.group(1).lower()]),
        text,
        flags=re.IGNORECASE,
    )


def _two_digit_words(s: str) -> int | None:
    s = s.strip().lower().replace("-", " ")
    if s.isdigit():
        return int(s)
    parts = s.split()
    if len(parts) == 1:
        w = parts[0]
        return TEENS.get(w) or TENS.get(w) or UNITS.get(w)
    if len(parts) == 2 and parts[0] in TENS and parts[1] in UNITS:
        return TENS[parts[0]] + UNITS[parts[1]]
    return None


def _year_words(s: str) -> int | None:
    """'nineteen eighty four' -> 1984, 'two thousand one' -> 2001."""
    s = s.lower().replace("-", " ").strip()
    m = re.match(r"(nineteen|twenty)\s+(.+)", s)
    if m:
        tail = _two_digit_words(m.group(2))
        if tail is not None:
            return (1900 if m.group(1) == "nineteen" else 2000) + tail
    m = re.match(r"two thousand(?: and)?\s*(.*)", s)
    if m:
        tail = _two_digit_words(m.group(1)) if m.group(1) else 0
        if tail is not None:
            return 2000 + tail
    return None


def _day_from(token: str) -> int | None:
    token = token.lower().strip().replace("-", " ")
    m = re.match(r"(\d{1,2})(st|nd|rd|th)?$", token)
    if m:
        return int(m.group(1))
    if token in ORDINALS:
        return ORDINALS[token]
    parts = token.split()
    if len(parts) == 2 and parts[0] in ("twenty", "thirty") and parts[1] in ORDINALS:
        return TENS[parts[0]] + ORDINALS[parts[1]]
    return None


def _fix_year(y: int) -> int:
    if y < 100:
        return 1900 + y if y > 25 else 2000 + y
    return y


def _safe_date(y: int, m: int, d: int) -> str | None:
    try:
        return date(_fix_year(y), m, d).isoformat()
    except ValueError:
        return None


_ORD_WORD = (
    r"(?:\d{1,2}(?:st|nd|rd|th)?|(?:twenty|thirty)[- ](?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth)|"
    + "|".join(ORDINALS)
    + ")"
)
_YEAR = r"(\d{4}|\d{2}|(?:nineteen|twenty)[- ]\w+(?:[- ]\w+)?|two thousand(?: and)?(?: \w+)?)"


def find_date(text: str) -> str | None:
    """Return an ISO date (YYYY-MM-DD) found in free text, or None."""
    t = text.lower()
    # ISO 1984-03-14
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", t)
    if m:
        return _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    # US numeric 3/14/1984 or 3-14-84
    m = re.search(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})\b", t)
    if m:
        return _safe_date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    months = "|".join(sorted(MONTHS, key=len, reverse=True))
    # March 14th, 1984 / March the fourteenth nineteen eighty four
    m = re.search(rf"\b({months})\.?\s+(?:the\s+)?({_ORD_WORD})(?:,)?\s+(?:of\s+)?{_YEAR}", t)
    if m:
        y = int(m.group(3)) if m.group(3).isdigit() else _year_words(m.group(3))
        d = _day_from(m.group(2))
        if y and d:
            return _safe_date(y, MONTHS[m.group(1)], d)
    # 14th of March 1984
    m = re.search(rf"\b(?:the\s+)?({_ORD_WORD})\s+(?:of\s+)?({months})(?:,)?\s+{_YEAR}", t)
    if m:
        y = int(m.group(3)) if m.group(3).isdigit() else _year_words(m.group(3))
        d = _day_from(m.group(1))
        if y and d:
            return _safe_date(y, MONTHS[m.group(2)], d)
    return None


def find_zip(text: str) -> str | None:
    """Return a 5-digit ZIP found in free text (digits, spaced digits or digit words), or None."""
    t = _words_to_digits(text)
    # Remove dates first so '1984' + a digit isn't read as a ZIP.
    t = re.sub(r"\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b", " ", t)
    m = re.search(r"\b(\d{5})(?:-\d{4})?\b", t)
    if m:
        return m.group(1)
    m = re.search(r"\b(\d)[\s,.-]+(\d)[\s,.-]+(\d)[\s,.-]+(\d)[\s,.-]+(\d)\b", t)
    if m:
        return "".join(m.groups())
    return None


# A card number read aloud: 13-19 digits, spoken as digits or digit words, with any spacing.
_CARD_RUN = re.compile(r"(?<!\d)(?:\d[\s,.-]*){12,18}\d(?!\d)")
# The other half of a card: "the CVV is 1 2 3", "expires 04/27".
_CARD_EXTRA = re.compile(r"\b(cvv|cvc|security code|expir\w*|exp\.?)\b\D{0,15}\d(?:[\d\s/.-]{0,8}\d)?", re.IGNORECASE)


def strip_card_data(text: str) -> tuple[str, bool]:
    """Remove a spoken card number (and CVV / expiry next to it). Returns (clean_text, found).

    Runs on the raw STT text, before it is stored or sent to the model, so card digits never
    reach the database, the logs or the LLM provider.
    """
    t = _words_to_digits(text)
    if not _CARD_RUN.search(t):
        return text, False
    t = _CARD_RUN.sub("[card number removed]", t)
    t = _CARD_EXTRA.sub(r"\1 [removed]", t)
    return t, True


# What Whisper writes for non-speech: "[BLANK_AUDIO]", "(upbeat music)", "*cough*", "♪♪", "...".
_NOISE = re.compile(r"^\s*(?:[\[(*♪][^\])*♪]*[\])*♪]?\s*)+$|^[\W_]*$")


def is_noise(text: str) -> bool:
    """True if a transcript has no words in it, only a non-speech tag or punctuation."""
    return bool(_NOISE.match(text))
