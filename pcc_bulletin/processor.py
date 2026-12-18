import logging
import re
from datetime import date
from pathlib import Path

from .alerts import raise_alarm
from .claude_client import ClaudeAPIError, correct_dates, generate_email
from .config import Config
from .dates import (
    date_reference,
    fix_day_names,
    sort_date_rows,
    sunday_from_text,
    unmatched_dates,
)
from .docx_builder import build_docx
from .failure_state import record_failure
from .pdf_utils import extract_text
from .sermon_notes import find_sermon_notes

# Matches "Bulletin-MM-DD-YYYY.pdf" (case-sensitive). Thunderbird sometimes saves
# attachments with spaces before the extension, so any number of them is allowed.
BULLETIN_PATTERN = re.compile(r"^Bulletin-(\d{2})-(\d{2})-(\d{4}) *\.pdf$")

log = logging.getLogger(__name__)


def parse_sunday_from_filename(pdf_path: Path) -> date | None:
    """Extract the Sunday date encoded in a bulletin filename, or None if it doesn't match."""
    m = BULLETIN_PATTERN.match(pdf_path.name)
    if not m:
        return None
    month, day, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return date(year, month, day)


def output_path_for(pdf_path: Path) -> Path:
    """
    Return the .docx output path for a given bulletin PDF. Spaces before the
    PDF's extension are dropped, so the output name is always clean.
    """
    return pdf_path.parent / f"{pdf_path.stem.rstrip(' ')}-email.docx"


def is_processed(pdf_path: Path) -> bool:
    """
    True if an output .docx already exists for this bulletin, allowing any
    number of spaces before its extension.
    """
    base = re.escape(output_path_for(pdf_path).stem)
    pattern = re.compile(rf"^{base} *\.docx$")
    folder = pdf_path.parent
    return folder.is_dir() and any(pattern.match(p.name) for p in folder.iterdir())


def process_bulletin(pdf_path: Path, config: Config) -> Path:
    """
    Process one bulletin PDF end-to-end.

    1. Extract text from the PDF.
    2. Look for matching sermon notes (derived from the date in the filename).
    3. Call Claude to generate the email summary, with a calendar of the
       bulletin's dates so it can copy the right day names.
    4. Final review: check every date against the bulletin and correct the
       day names (see review_dates).
    5. Build a .docx and write it next to the source file.

    Returns the path of the generated .docx.
    """
    sunday = parse_sunday_from_filename(pdf_path)
    bulletin_text = extract_text(pdf_path)
    anchor = sunday or sunday_from_text(bulletin_text) or date.today()
    reference = date_reference(bulletin_text, anchor)

    sermon_notes_text = ""
    if sunday is not None:
        notes_path = find_sermon_notes(sunday, config.sermon_notes_root)
        if notes_path is not None:
            sermon_notes_text = extract_text(notes_path)

    try:
        email_text = generate_email(
            bulletin_text, config.api_key, sermon_notes_text, config.model, reference
        )
    except ClaudeAPIError as exc:
        # Record first: the error-log append below re-triggers the path watcher.
        record_failure(pdf_path)
        report_claude_failure(pdf_path, config, exc, has_sermon_notes=bool(sermon_notes_text))
        raise
    email_text = review_dates(email_text, bulletin_text, anchor, reference, config)
    docx_bytes = build_docx(email_text)

    out_path = output_path_for(pdf_path)
    out_path.write_bytes(docx_bytes)
    return out_path


def review_dates(
    email_text: str, bulletin_text: str, anchor: date, reference: str, config: Config
) -> str:
    """
    Final pass over the generated email before it is written.

    1. Dates that appear nowhere in the bulletin go back to Claude once, with
       the bulletin, to be replaced by the bulletin's date for that event.
    2. Every day name next to a date is set from the calendar, whatever
       Claude wrote.
    3. The events table is put in date order.

    Dates that still don't match the bulletin are logged as warnings.
    """
    problems = unmatched_dates(email_text, bulletin_text, anchor)
    if problems:
        log.warning("Dates in the draft not found in the bulletin: %s", "; ".join(problems))
        try:
            revised = correct_dates(
                email_text, bulletin_text, problems, reference, config.api_key, config.model
            )
        except ClaudeAPIError as exc:
            log.warning("Date review call failed, keeping the draft's dates: %s", exc)
        else:
            if _same_shape(email_text, revised):
                email_text = revised
            else:
                log.warning("Date review changed the email's layout; keeping the draft.")

    email_text, fixes = fix_day_names(email_text, anchor)
    for fix in fixes:
        log.info("Corrected day name: %r -> %r", fix.original, fix.corrected)

    email_text = sort_date_rows(email_text, anchor)

    for leftover in unmatched_dates(email_text, bulletin_text, anchor):
        log.warning("Date not found in the bulletin, check it by hand: %s", leftover)
    return email_text


def _same_shape(before: str, after: str) -> bool:
    """True if a revision kept the table marker and every table row."""

    def rows(text: str) -> int:
        return sum(line.startswith("DATE_ROW:") for line in text.splitlines())

    marker = "UPCOMING_TABLE"
    return (marker in after) == (marker in before) and rows(after) == rows(before)


def report_claude_failure(
    pdf_path: Path, config: Config, exc: Exception, has_sermon_notes: bool
) -> None:
    """Log, record and email a Claude API failure. Never raises."""
    details = (
        f"Step: generating the email text with the Claude API\n"
        f"Bulletin: {pdf_path}\n"
        f"Model: {config.model}\n"
        f"Sermon notes included: {'yes' if has_sermon_notes else 'no'}\n"
        f"\nError:\n{exc}\n"
        f"\nNo -email.docx was written for this bulletin. Once the problem is fixed, rerun with:\n"
        f"  pcc-bulletin '{pdf_path}'\n"
        f"or ./force-run.sh from the repo if this is the newest bulletin."
    )
    raise_alarm(f"CLAUDE API FAILURE for {pdf_path.name}", details)
