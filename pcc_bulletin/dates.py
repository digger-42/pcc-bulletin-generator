"""
Calendar checks for the generated email.

Claude is good at copying dates but bad at working out which day of the week a
date falls on. Everything here is plain calendar arithmetic, so the day names
in the final email never depend on the model getting them right.
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta

_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_DAY_FULL = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_DAY_ABBR = [d[:3] for d in _DAY_FULL]

_MONTH = (
    r"(?P<month>Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|"
    r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
# "December 21", "Dec. 21st", "Jan 03", "January 10, 2027"
_DATE = rf"\b{_MONTH}\.?\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?!\d)(?:,?\s+(?P<year>\d{{4}})\b)?"
_WEEKDAY = (
    r"\b(?P<wd>(?:Sun|Mon|Tues|Wednes|Thurs|Fri|Satur)day|"
    r"SUNDAY|MONDAY|TUESDAY|WEDNESDAY|THURSDAY|FRIDAY|SATURDAY|"
    r"Sun|Mon|Tues?|Wed|Thu(?:rs?)?|Fri|Sat|SUN|MON|TUE|WED|THU|FRI|SAT)\b(?P<dot>\.?)"
)

DATE_RE = re.compile(_DATE)
# "Sunday, December 21", "Sun, Dec 21", "Thursday, the 24th of December" is not handled.
_WEEKDAY_BEFORE = re.compile(rf"{_WEEKDAY},?\s+(?:the\s+)?{_DATE}")
# "December 21 (Monday)"
_WEEKDAY_AFTER = re.compile(rf"{_DATE}\s*\(\s*{_WEEKDAY}\s*\)")

# How far from the bulletin's Sunday a date without a year may be.
_LOOK_BACK = timedelta(days=180)

# Rows like "Now through Sun, Jan 3" are ongoing, so they sort first.
_ONGOING = re.compile(r"^\s*(?:now|through|thru|until|ongoing)\b", re.IGNORECASE)


@dataclass(frozen=True)
class DayNameFix:
    original: str
    corrected: str


def resolve_date(month: str, day: str, year: str | None, anchor: date) -> date | None:
    """
    The date that "month day [year]" means in a bulletin for Sunday *anchor*.
    With no year, the one within half a year before the anchor or the
    following months, so "January 10" in a December bulletin is next year.
    """
    m = _MONTHS[month[:3].lower()]
    d = int(day)
    if year:
        try:
            return date(int(year), m, d)
        except ValueError:
            return None
    for y in (anchor.year - 1, anchor.year, anchor.year + 1):
        try:
            candidate = date(y, m, d)
        except ValueError:
            continue
        if anchor - _LOOK_BACK <= candidate < anchor - _LOOK_BACK + timedelta(days=366):
            return candidate
    return None


def _match_date(m: re.Match, anchor: date) -> date | None:
    return resolve_date(m.group("month"), m.group("day"), m.group("year"), anchor)


def dates_in(text: str, anchor: date) -> list[date]:
    """Every calendar date written in *text*, in order of appearance."""
    found = []
    for m in DATE_RE.finditer(text):
        d = _match_date(m, anchor)
        if d is not None:
            found.append(d)
    return found


def day_name_like(written: str, actual: date) -> str:
    """The correct day name for *actual*, in the same style as *written*."""
    idx = actual.weekday()
    name = _DAY_FULL[idx] if written.lower().endswith("day") else _DAY_ABBR[idx]
    return name.upper() if written.isupper() and len(written) > 1 else name


def fix_day_names(text: str, anchor: date) -> tuple[str, list[DayNameFix]]:
    """
    Correct every day name written next to a date ("Sun, Dec 21" ->
    "Mon, Dec 21"), keeping the full or short form that was used.
    Returns the corrected text and the list of changes.
    """
    fixes: list[DayNameFix] = []

    def _fix(m: re.Match) -> str:
        actual = _match_date(m, anchor)
        written = m.group("wd")
        if actual is None:
            return m.group(0)
        right = day_name_like(written, actual)
        if right.lower() == written.lower() or (
            # "Tues"/"Thurs" are fine short forms of the right day
            len(written) < 6
            and right[:3].lower() == written[:3].lower()
        ):
            return m.group(0)
        start, end = m.span("wd")
        offset = m.start()
        fixed = m.group(0)[: start - offset] + right + m.group(0)[end - offset :]
        fixes.append(DayNameFix(m.group(0), fixed))
        return fixed

    text = _WEEKDAY_BEFORE.sub(_fix, text)
    text = _WEEKDAY_AFTER.sub(_fix, text)
    return text, fixes


def unmatched_dates(email_text: str, bulletin_text: str, anchor: date) -> list[str]:
    """
    Dates written in the email that appear nowhere in the bulletin, as the
    text that holds them. The bulletin's own Sunday always counts as found.
    """
    source = set(dates_in(bulletin_text, anchor)) | {anchor}
    missing = []
    for m in DATE_RE.finditer(email_text):
        d = _match_date(m, anchor)
        if d is not None and d not in source:
            missing.append(m.group(0))
    return missing


def date_reference(bulletin_text: str, anchor: date) -> str:
    """
    A list of every date in the bulletin with its real day name, for the
    prompt, so Claude can copy day names instead of working them out.
    """
    lines = [
        f"This bulletin is for {anchor:%A}, {anchor:%B} {anchor.day}, {anchor.year}.",
        "Every date mentioned in the bulletin, with its correct day of the week:",
    ]
    for d in sorted(set(dates_in(bulletin_text, anchor)) | {anchor}):
        lines.append(f"- {d:%A}, {d:%B} {d.day}, {d.year}")
    return "\n".join(lines)


def sort_date_rows(email_text: str, anchor: date) -> str:
    """Put the DATE_ROW lines in date order, ongoing items first, keeping their place."""
    lines = email_text.split("\n")
    idx = [i for i, line in enumerate(lines) if line.startswith("DATE_ROW:")]

    def key(line: str) -> date:
        when = line.split("|", 1)[1] if "|" in line else ""
        if _ONGOING.match(when):
            return date.min
        found = dates_in(when, anchor)
        return found[0] if found else date.max

    rows = sorted((lines[i] for i in idx), key=key)
    for i, row in zip(idx, rows, strict=True):
        lines[i] = row
    return "\n".join(lines)


def sunday_from_text(bulletin_text: str) -> date | None:
    """The first full date (with a year) in the bulletin, normally its Sunday."""
    for m in DATE_RE.finditer(bulletin_text):
        if m.group("year"):
            d = _match_date(m, date.today())
            if d is not None:
                return d
    return None
