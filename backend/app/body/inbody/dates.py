"""
app/body/inbody/dates.py
========================

WHY THIS FILE EXISTS
--------------------
The test date decides which reading is the latest, whether Katch-McArdle may use it (≤ 90
days) and rule I8 (not over 2 years old). InBody prints it in more than one order, even on the
same model. The owner's own InBody 370S sheets show both `2026.09.26. 14:06` and
`11.07.2023. 18:51`. Reading the date is arithmetic, not a model's job: the model copies it as
printed (like every other number) and this module reads it.

HOW IT WORKS
------------
- ISO 8601, then year first (`YYYY.MM.DD`, `YYYY/MM/DD`, `YYYY-MM-DD`), then year last
  (`DD.MM.YYYY` / `MM/DD/YYYY`), each with an optional trailing dot and an optional `HH:MM`.
- Year last is only certain when one of the first two numbers is over 12 (or both are equal).
  Otherwise (`04.09.2023`) day-month is assumed, InBody's order outside the US, and the date
  is **not sure**: the reading is flagged `date:measured_at` and the user checks it.
- Anything unreadable, or no date at all, is not sure either: the upload's time is used and
  flagged. A date is never silently guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

YEAR_FIRST = re.compile(r"(\d{4})[./-](\d{1,2})[./-](\d{1,2})")
YEAR_LAST = re.compile(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})")
TIME = re.compile(r"(\d{1,2}):(\d{2})(?::(\d{2}))?")
NOON = time(12)


@dataclass(frozen=True)
class PrintedDate:
    at: datetime | None  # None: no readable date on the sheet
    sure: bool


def _time(text: str) -> time | None:
    m = TIME.search(text)
    if not m:
        return None
    try:
        return time(int(m[1]), int(m[2]), int(m[3] or 0))
    except ValueError:
        return None


def read_printed(printed: str | None, tz: str) -> PrintedDate:
    """The sheet's test time from its printed text, and whether that reading is certain."""
    if not printed or not printed.strip():
        return PrintedDate(None, False)
    text = printed.strip()
    zone = ZoneInfo(tz)
    try:
        iso = datetime.fromisoformat(text)
        return PrintedDate(iso if iso.tzinfo else iso.replace(tzinfo=zone), True)
    except ValueError:
        pass
    day: date | None = None
    sure = True
    try:
        if m := YEAR_FIRST.search(text):
            day = date(int(m[1]), int(m[2]), int(m[3]))
        elif m := YEAR_LAST.search(text):
            a, b, year = int(m[1]), int(m[2]), int(m[3])
            if a > 12 or a == b:
                day = date(year, b, a)  # day first
            elif b > 12:
                day = date(year, a, b)  # month first (US)
            else:
                day, sure = date(year, b, a), False  # ambiguous: day first assumed
    except ValueError:  # e.g. 31.02.2026
        return PrintedDate(None, False)
    if day is None:
        return PrintedDate(None, False)
    return PrintedDate(datetime.combine(day, _time(text) or NOON, zone), sure)
