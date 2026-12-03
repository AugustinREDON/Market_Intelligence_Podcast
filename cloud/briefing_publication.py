"""Publish accepted briefings without generating or deleting anything."""

from datetime import datetime, timezone
import re

from cloud.acceptance import load_accepted_briefing, text_sha256
from cloud.prepare_publication import prepare_manifest


def publish_briefing(
    *,
    run_id,
    run_storage,
    publication_storage,
    published_at=None,
):
    """Verify, merge, preserve Markdown, then conditionally update manifest."""
    accepted = load_accepted_briefing(
        run_id=run_id,
        storage=run_storage,
    )
    context = accepted["run_context"]
    markdown = accepted["briefing_markdown"]

    # Explicitly require the exact original text, including whitespace.
    if text_sha256(markdown) != accepted["acceptance"]["briefing_sha256"]:
        raise ValueError("Exact Markdown does not match its acceptance")

    if published_at is None:
        published_at = (
            datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        )

    base, etag = publication_storage.read_manifest()

    # Reuse existing metadata extraction and 14-day retention logic.
    candidate, removed, filename = prepare_manifest(
        base, context, markdown, published_at
    )

    edition_id = context["episode_date"]
    previous = next(
        (
            entry for entry in base["editions"]
            if entry["editionId"] == edition_id
        ),
        None,
    )
    target = next(
        entry for entry in candidate["editions"]
        if entry["editionId"] == edition_id
    )
    prior_briefing = previous.get("briefing") if previous else None

    if prior_briefing is not None:
        if not isinstance(prior_briefing, dict):
            raise ValueError("Existing briefing metadata must be an object")

        prior_url = prior_briefing.get("markdownUrl")
        expected_url = f"briefings/{filename}"

        if prior_url == expected_url:
            # An identical publication retains its original publication time
            # and any existing takeaways/source metadata.
            for field in ("status", "title", "summary", "markdownUrl"):
                if prior_briefing.get(field) != target["briefing"][field]:
                    raise ValueError(
                        f"Existing metadata for this report differs: {field}"
                    )
            target["briefing"] = prior_briefing.copy()
        else:
            match = (
                re.fullmatch(
                    r"briefings/briefing-"
                    r"([0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{3})\.md",
                    prior_url,
                )
                if isinstance(prior_url, str)
                else None
            )
            if match is None or match[1][:10] != edition_id:
                raise ValueError(
                    "Existing briefing identity is unfamiliar; review "
                    "before replacing it"
                )
            if match[1] >= run_id:
                raise ValueError(
                    "Refusing to replace a newer briefing with an older run"
                )

    # Avoid changing generatedAt merely because the publisher ran again.
    unchanged = candidate["editions"] == base["editions"]
    if unchanged:
        candidate = base

    # Even on a repeat, verify that the referenced Markdown exists unchanged.
    markdown_status = publication_storage.preserve_briefing(
        run_id=run_id,
        content=markdown.encode("utf-8"),
    )

    manifest_status = "unchanged"
    if not unchanged:
        manifest_status = publication_storage.replace_manifest(
            manifest=candidate,
            expected_etag=etag,
        )

    return {
        "run_id": run_id,
        "markdown_status": markdown_status,
        "manifest_status": manifest_status,
        "removed_edition_ids": removed,
        "generation_requested": False,
    }