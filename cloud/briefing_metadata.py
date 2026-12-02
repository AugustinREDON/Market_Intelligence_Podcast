"""Extract website metadata from v2 briefing Markdown.

Storage and publishing belong to the caller.
"""

import re


HEADING = re.compile(
    r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*$",
    re.MULTILINE,
)


def _plain_text(text, field):

    # Omit a trailing parenthetical source link attached to numbered
    # footnotes from metadata. The original briefing remains untouched.
    text = re.sub(
        r"(\[\^[0-9]+\](?:\[\^[0-9]+\])*)"
        r"[ \t]+\(\[[^\]\n]+\]\(https?://[^()\s]+\)\)[ \t]*$",
        r"\1",
        text,
    )

    # Remove numbered footnote references, preserving adjacent punctuation.
    text = re.sub(r"\[\^[0-9]+\]", "", text)

    # Remove paired emphasis and inline-code markers.
    for pattern in (
        r"\*\*(.+?)\*\*",
        r"__(.+?)__",
        r"\*([^*\n]+)\*",
        r"_([^_\n]+)_",
        r"`([^`\n]+)`",
    ):
        text = re.sub(pattern, r"\1", text)

    # v2 keeps URLs in source definitions, outside these metadata fields.
    # Reject unsupported markup instead of silently producing broken text.
    if re.search(r"[\[\]<>`*]|https?://", text, re.IGNORECASE):
        raise ValueError(f"{field} contains unsupported Markdown or a URL")

    text = " ".join(text.split())
    if not text:
        raise ValueError(f"{field} is empty")

    return text


def extract_briefing_metadata(markdown):
    """Return plain-text title and summary without modifying the briefing."""
    if not isinstance(markdown, str) or not markdown.strip():
        raise ValueError("Briefing Markdown must be a non-empty string")

    markdown = markdown.replace("\r\n", "\n").replace("\r", "\n")
    headings = list(HEADING.finditer(markdown))

    titles = [heading for heading in headings if heading.group(1) == "#"]
    if len(titles) != 1:
        raise ValueError("Briefing must contain exactly one H1 title")

    summaries = [
        heading
        for heading in headings
        if heading.group(1) == "##"
        and heading.group(2).strip().casefold() == "executive summary"
    ]
    if len(summaries) != 1:
        raise ValueError(
            "Briefing must contain exactly one Executive Summary heading"
        )

    summary_heading = summaries[0]
    if titles[0].start() >= summary_heading.start():
        raise ValueError("Briefing title must precede Executive Summary")

    end = next(
        (
            heading.start()
            for heading in headings
            if heading.start() > summary_heading.start()
        ),
        len(markdown),
    )
    summary = markdown[summary_heading.end():end].strip()

    if not summary or re.search(r"\n[ \t]*\n", summary):
        raise ValueError("Executive Summary must contain one paragraph")

    if re.search(r"^[ \t]*(?:[-*+][ \t]|[0-9]+[.)][ \t]|[>|`~])", summary, re.MULTILINE):
        raise ValueError("Executive Summary must be prose, not a list or block")

    return {
        "title": _plain_text(titles[0].group(2), "Title"),
        "summary": _plain_text(summary, "Executive Summary"),
    }