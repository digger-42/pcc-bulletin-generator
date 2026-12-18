import anthropic

from .prompts import DATE_REVIEW_PROMPT, SYSTEM_PROMPT

_NOTES_PREAMBLE = (
    "\n\nSERMON NOTES SUPPLEMENT (use to enrich the opening paragraph):\n"
    "The following sermon notes give you additional detail about this Sunday's message. "
    "Use them to name the speaker, identify the scripture passages to read, and describe "
    "the theme in a way that prepares and invites the reader. "
    "Weave this into the first paragraph naturally.\n\n"
)

_DATES_PREAMBLE = (
    "\n\nDATE REFERENCE (worked out from a calendar, so it is always right):\n"
    "Copy day names from this list. Never work out a day of the week yourself.\n\n"
)

# The SDK retries connection errors, 408/409/429 and 5xx responses with backoff.
MAX_RETRIES = 3


class ClaudeAPIError(RuntimeError):
    """The Claude API call failed or returned something unusable."""


def _describe(exc: Exception) -> str:
    """One-paragraph summary of an SDK exception, with status and request id if present."""
    parts = [f"{type(exc).__name__}: {exc}"]
    status = getattr(exc, "status_code", None)
    if status is not None:
        parts.append(f"HTTP status: {status}")
    request_id = getattr(exc, "request_id", None)
    if request_id:
        parts.append(f"Request id: {request_id}")
    if isinstance(exc, (anthropic.APIConnectionError, anthropic.RateLimitError)) or (
        isinstance(status, int) and status >= 500
    ):
        parts.append(f"(Gave up after {MAX_RETRIES} retries.)")
    return "\n".join(parts)


def generate_email(
    bulletin_text: str,
    api_key: str,
    sermon_notes: str = "",
    model: str = "claude-sonnet-4-6",
    date_reference: str = "",
) -> str:
    """
    Call Claude to produce the bulletin email text.

    *date_reference* lists the bulletin's dates with their real day names, so
    Claude copies day names rather than working them out.

    Raises ClaudeAPIError if the call fails (after retries) or the response is
    empty, truncated, refused, or otherwise unusable.
    """
    user_content = f"Here is the bulletin text:\n\n{bulletin_text}"
    if sermon_notes:
        user_content += f"{_NOTES_PREAMBLE}{sermon_notes}"
    if date_reference:
        user_content += f"{_DATES_PREAMBLE}{date_reference}"
    return _ask(SYSTEM_PROMPT, user_content, api_key, model)


def correct_dates(
    email_text: str,
    bulletin_text: str,
    problems: list[str],
    date_reference: str,
    api_key: str,
    model: str = "claude-sonnet-4-6",
) -> str:
    """
    Ask Claude to fix dates in the draft that don't appear in the bulletin.
    Returns the corrected draft. Raises ClaudeAPIError like generate_email.
    """
    listed = "\n".join(f"- {p}" for p in problems)
    user_content = (
        f"BULLETIN TEXT:\n\n{bulletin_text}\n\n"
        f"DATE REFERENCE:\n{date_reference}\n\n"
        f"These dates in the draft were not found anywhere in the bulletin:\n{listed}\n\n"
        f"DRAFT EMAIL:\n\n{email_text}"
    )
    return _ask(DATE_REVIEW_PROMPT, user_content, api_key, model)


def _ask(system: str, user_content: str, api_key: str, model: str) -> str:
    try:
        client = anthropic.Anthropic(api_key=api_key, max_retries=MAX_RETRIES)
        message = client.messages.create(
            model=model,
            max_tokens=1500,
            system=system,
            messages=[{"role": "user", "content": user_content}],
        )
    except anthropic.AnthropicError as exc:
        raise ClaudeAPIError(_describe(exc)) from exc

    stop_reason = getattr(message, "stop_reason", None)
    if stop_reason == "max_tokens":
        raise ClaudeAPIError(
            "Claude's response was cut off at the max_tokens limit, so the email is incomplete."
        )
    if stop_reason == "refusal":
        raise ClaudeAPIError("Claude declined to generate the email (stop_reason=refusal).")

    text = "".join(
        block.text for block in (message.content or []) if getattr(block, "type", "") == "text"
    )
    if not text.strip():
        raise ClaudeAPIError(
            f"Claude returned no text (stop_reason={stop_reason}, "
            f"{len(message.content or [])} content block(s))."
        )
    return text
