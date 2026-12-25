"""Phone-number normalisation. Every do-not-call write and lookup goes through `to_e164`, so a
number typed as "+1 (212) 555-0101" matches the stored "+12125550101"."""

from __future__ import annotations

import re


def to_e164(raw: str) -> str | None:
    """Return the number in E.164 form ("+12125550101"), or None if it cannot be a phone number.

    North American numbers may be given without the country code. Other numbers need a leading "+".
    """
    s = raw.strip()
    digits = re.sub(r"\D", "", s)
    if s.startswith("+"):
        return f"+{digits}" if 8 <= len(digits) <= 15 else None
    if len(digits) == 10:
        return f"+1{digits}"
    if len(digits) == 11 and digits.startswith("1"):
        return f"+{digits}"
    return None
