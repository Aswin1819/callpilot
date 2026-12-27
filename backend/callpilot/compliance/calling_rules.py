"""Per-state calling windows: when may we ring this customer, in their local time?

The rules live in ``calling_rules.json`` next to this file, so a compliance
person can update a state without touching code. That file is illustrative,
not legal advice: verify it with counsel before any real calls.

Three layers, and the strictest wins for every call:

    federal floor  8:00-21:00 (TCPA)
    company window CALLING_WINDOW_START_HOUR..CALLING_WINDOW_END_HOUR (default 9-20)
    state rule     calling_rules.json, or its conservative default for unlisted states

On top of hours, a state rule can forbid Saturdays, Sundays or federal
holidays. "Local time" is always the customer's own time zone (customer.timezone),
so daylight-saving changes and the date line are handled by zoneinfo, not by us.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

RULES_FILE = Path(__file__).with_name("calling_rules.json")
_DAY_KEYS = {5: "saturday", 6: "sunday"}  # weekday() numbers


@dataclass(frozen=True)
class WindowDecision:
    allowed: bool
    reason: str
    local: datetime
    start: time | None = None  # effective window for that local day (None = no calls that day)
    end: time | None = None
    rule_source: str = ""


@lru_cache(maxsize=1)
def load_rules(path: str | None = None) -> dict:
    return json.loads(Path(path or RULES_FILE).read_text(encoding="utf-8"))


def _t(hhmm: str) -> time:
    h, m = hhmm.split(":")
    return time(int(h), int(m))


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """n-th given weekday of a month (n=-1 for the last one)."""
    if n > 0:
        d = date(year, month, 1)
        d += timedelta(days=(weekday - d.weekday()) % 7)
        return d + timedelta(weeks=n - 1)
    d = date(year, month + 1, 1) - timedelta(days=1) if month < 12 else date(year, 12, 31)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


@lru_cache(maxsize=16)
def federal_holidays(year: int) -> frozenset[date]:
    """US federal holidays for a year, plus the weekday they are observed on (Sat -> Fri, Sun -> Mon)."""
    fixed = [date(year, 1, 1), date(year, 6, 19), date(year, 7, 4), date(year, 11, 11), date(year, 12, 25)]
    moving = [
        _nth_weekday(year, 1, 0, 3),  # Martin Luther King Jr. Day: 3rd Monday of January
        _nth_weekday(year, 2, 0, 3),  # Washington's Birthday: 3rd Monday of February
        _nth_weekday(year, 5, 0, -1),  # Memorial Day: last Monday of May
        _nth_weekday(year, 9, 0, 1),  # Labor Day: 1st Monday of September
        _nth_weekday(year, 10, 0, 2),  # Columbus Day: 2nd Monday of October
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving: 4th Thursday of November
    ]
    days = set(fixed) | set(moving)
    for d in fixed:
        if d.weekday() == 5:
            days.add(d - timedelta(days=1))
        elif d.weekday() == 6:
            days.add(d + timedelta(days=1))
    # New Year's Day on a Saturday is observed on Friday 31 December of the year before.
    nxt = date(year + 1, 1, 1)
    if nxt.weekday() == 5:
        days.add(nxt - timedelta(days=1))
    return frozenset(days)


def rule_for_state(state: str | None, rules: dict | None = None) -> tuple[str, dict]:
    """(label, rule) for a two-letter state code; the conservative default if unlisted or unknown."""
    rules = rules or load_rules()
    code = (state or "").strip().upper()
    if code in rules["states"]:
        return code, rules["states"][code]
    return "default", rules["default"]


def check_window(
    tz: str,
    state: str | None,
    now_utc: datetime,
    company_start_hour: int,
    company_end_hour: int,
    rules: dict | None = None,
) -> WindowDecision:
    """May we call right now? Strictest of federal, company and state rules, in the callee's local time."""
    rules = rules or load_rules()
    local = now_utc.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(tz))
    label, rule = rule_for_state(state, rules)
    where = f"{label} rule" if label != "default" else "default rule: state not listed"
    src = rule.get("source", "")

    if rule.get("holidays") and local.date() in federal_holidays(local.year):
        return WindowDecision(
            False, f"{local:%a %d %b} is a federal holiday; {where} allows no calls.", local, None, None, src
        )
    day_key = _DAY_KEYS.get(local.weekday())
    day = rule.get(day_key, rule) if day_key else rule  # missing saturday/sunday key = same as weekdays
    if day is None:
        return WindowDecision(False, f"No calls on {day_key.title()}s ({where}).", local, None, None, src)

    fed = rules["federal"]
    start = max(_t(fed["start"]), time(company_start_hour), _t(day["start"]))
    end = min(_t(fed["end"]), time(company_end_hour) if company_end_hour < 24 else time(23, 59), _t(day["end"]))
    window = f"{start:%H:%M}-{end:%H:%M}"
    if start <= local.time().replace(tzinfo=None) < end:
        return WindowDecision(True, f"Inside {window} ({where}).", local, start, end, src)
    return WindowDecision(
        False,
        f"It is {local:%a %H:%M} for the customer ({tz}); allowed window is {window} ({where}).",
        local,
        start,
        end,
        src,
    )
