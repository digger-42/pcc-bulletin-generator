from datetime import date

import pytest

from pcc_bulletin.dates import (
    date_reference,
    dates_in,
    fix_day_names,
    resolve_date,
    sort_date_rows,
    sunday_from_text,
    unmatched_dates,
)

SUNDAY = date(2026, 12, 20)

# The parts of the 12-20-2026 bulletin that carry dates, as PyMuPDF extracts them.
BULLETIN = """Welcome
December 20, 2026
Giving Report December 6, 2026
The Longest Night December 21st  at 7 pm
Christmas Eve Service December 24th  at 7 pm
Plainfield Express Now – January 3rd
PCC 101: Learn about the history, vision, and values of PCC.
Next class: January 10
Baptism 101: Learn about the incredible beauty and importance of baptism.
Next class: January 17
Involvement 101: Learn about the many opportunities to serve.
Next class: January 24
 DWS resumes Jan 25 – May 27
Upcoming Events
Plainfield Express Now through Jan 3rd
The Longest Night Dec 21st 7:00 pm
Christmas Eve Dec 24th 7:00 pm
PCC 101 Jan 10th 9:30 am
Baptism 101 Jan 17th 9:30 am
"""

# What the generator produced for that bulletin: six wrong day names, one row out of order.
EMAIL = """Dear Plainfield Christian Church Friends,

The **Longest Night Service** on Sunday, December 21 at 7 pm was made for you.

Mark your calendar: the **Christmas Eve Service** is December 24 at 7 pm.

See the bulletin for details: https://pccmi.org/bulletin
UPCOMING_TABLE
DATE_ROW: Plainfield Express Card List | Now through Sat, Jan 03
DATE_ROW: The Longest Night Service | Sun, Dec 21 @ 7:00 pm
DATE_ROW: Christmas Eve Service | Wed, Dec 24 @ 7:00 pm
DATE_ROW: PCC 101 | Sat, Jan 10 @ 9:30 am
DATE_ROW: Baptism 101 | Sun, Jan 17 @ 9:30 am
DATE_ROW: DWS Resumes | Sun, Jan 25
DATE_ROW: Involvement 101 | Sun, Jan 24 @ 9:30 am"""


# ── resolve_date ────────────────────────────────────────────────────────────


def test_january_in_december_bulletin_is_next_year():
    assert resolve_date("January", "10", None, SUNDAY) == date(2027, 1, 10)


def test_recent_past_date_stays_in_this_year():
    assert resolve_date("Dec", "6", None, SUNDAY) == date(2026, 12, 6)


def test_explicit_year_wins():
    assert resolve_date("Jan", "10", "2026", SUNDAY) == date(2026, 1, 10)


def test_impossible_date_is_none():
    assert resolve_date("Feb", "30", None, SUNDAY) is None


def test_dates_in_reads_ordinals_ranges_and_leading_zeros():
    text = "Now – January 3rd; DWS resumes Jan 25 – May 27; Sat, Jan 03; Dec. 21st"
    assert dates_in(text, SUNDAY) == [
        date(2027, 1, 3),
        date(2027, 1, 25),
        date(2027, 5, 27),
        date(2027, 1, 3),
        date(2026, 12, 21),
    ]


# ── fix_day_names ───────────────────────────────────────────────────────────


def test_fixes_every_wrong_day_name_in_the_12_20_email():
    fixed, fixes = fix_day_names(EMAIL, SUNDAY)
    assert "on Monday, December 21 at 7 pm" in fixed
    assert "Now through Sun, Jan 03" in fixed
    assert "Mon, Dec 21 @ 7:00 pm" in fixed
    assert "Thu, Dec 24 @ 7:00 pm" in fixed
    assert "Sun, Jan 10 @ 9:30 am" in fixed
    assert "DWS Resumes | Mon, Jan 25" in fixed
    assert len(fixes) == 6


def test_correct_day_names_are_left_alone():
    text = "Sun, Jan 17 and Sunday, January 24 and Tues, Dec 22 and Thurs, Dec 24"
    fixed, fixes = fix_day_names(text, SUNDAY)
    assert fixed == text
    assert fixes == []


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("Wednesday, December 24", "Thursday, December 24"),
        ("Wed, Dec 24", "Thu, Dec 24"),
        ("Wed. Dec. 24th", "Thu. Dec. 24th"),
        ("WED, Dec 24", "THU, Dec 24"),
        ("January 25 (Sunday)", "January 25 (Monday)"),
        ("Sunday, January 10, 2026", "Saturday, January 10, 2026"),
    ],
)
def test_keeps_the_written_style(written, expected):
    assert fix_day_names(written, SUNDAY)[0] == expected


def test_day_name_without_a_date_is_untouched():
    text = "This Sunday, Steve Higgs continues the series."
    assert fix_day_names(text, SUNDAY)[0] == text


# ── unmatched_dates ─────────────────────────────────────────────────────────


def test_all_dates_in_the_12_20_email_come_from_the_bulletin():
    assert unmatched_dates(EMAIL, BULLETIN, SUNDAY) == []


def test_flags_a_date_the_bulletin_never_mentions():
    email = "PCC 101 is Sat, Jan 9 @ 9:30 am. Christmas Eve is Dec 24."
    assert unmatched_dates(email, BULLETIN, SUNDAY) == ["Jan 9"]


def test_bulletin_sunday_always_counts():
    assert unmatched_dates("This Sunday, December 20", "no dates here", SUNDAY) == []


# ── date_reference / sunday_from_text / sort_date_rows ──────────────────────


def test_date_reference_lists_real_day_names():
    ref = date_reference(BULLETIN, SUNDAY)
    assert "This bulletin is for Sunday, December 20, 2026." in ref
    assert "- Monday, December 21, 2026" in ref
    assert "- Thursday, December 24, 2027" not in ref
    assert "- Thursday, December 24, 2026" in ref
    assert "- Sunday, January 10, 2027" in ref
    assert "- Monday, January 25, 2027" in ref


def test_sunday_from_text():
    assert sunday_from_text(BULLETIN) == SUNDAY
    assert sunday_from_text("no year anywhere, Dec 21") is None


def test_sort_date_rows_orders_by_date_with_ongoing_first():
    text = sort_date_rows(EMAIL, SUNDAY)
    rows = [line.split("|")[0].strip() for line in text.splitlines() if "DATE_ROW" in line]
    assert rows == [
        "DATE_ROW: Plainfield Express Card List",
        "DATE_ROW: The Longest Night Service",
        "DATE_ROW: Christmas Eve Service",
        "DATE_ROW: PCC 101",
        "DATE_ROW: Baptism 101",
        "DATE_ROW: Involvement 101",
        "DATE_ROW: DWS Resumes",
    ]
    assert text.splitlines()[:8] == EMAIL.splitlines()[:8]


def test_sort_date_rows_puts_undated_rows_last():
    text = "DATE_ROW: TBD | Coming soon\nDATE_ROW: B | Sun, Jan 10"
    assert sort_date_rows(text, SUNDAY) == "DATE_ROW: B | Sun, Jan 10\nDATE_ROW: TBD | Coming soon"


def test_impossible_dates_are_skipped_everywhere():
    assert resolve_date("Feb", "30", "2027", SUNDAY) is None
    assert dates_in("Feb 30 and Dec 21", SUNDAY) == [date(2026, 12, 21)]
    assert fix_day_names("Mon, Feb 30", SUNDAY) == ("Mon, Feb 30", [])
    assert sunday_from_text("Feb 30, 2027 then December 20, 2026") == SUNDAY
