"""Prepare website publication files locally. No AWS calls or deletion."""

import argparse
from copy import deepcopy
from datetime import date, datetime, timedelta
import json
from pathlib import Path
from zoneinfo import ZoneInfo
from cloud.briefing_metadata import extract_briefing_metadata
from cloud.run_context import validate_run_context


TIMEZONE = ZoneInfo("America/Toronto")


def prepare_manifest(base, context, markdown, published_at):
    validate_run_context(context)
    if context["prompt_version"] not in {"v2", "v3"}: # change here for new prompt version
        raise ValueError("Website publication requires v2 or v3")

    now = datetime.fromisoformat(published_at)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Publication time must include a timezone offset")

    today = now.astimezone(TIMEZONE).date()
    oldest = today - timedelta(days=13)
    edition_date = date.fromisoformat(context["episode_date"])
    if not oldest <= edition_date <= today:
        raise ValueError("Edition is outside the current 14-day window")

    metadata = extract_briefing_metadata(markdown)

    manifest = deepcopy(base)
    if manifest.get("schemaVersion") != 1:
        raise ValueError("Expected website manifest schemaVersion 1")
    if manifest.get("isSampleContent") is not False:
        raise ValueError("Use a real publication manifest, not sample content")
    if not isinstance(manifest.get("publication"), dict):
        raise ValueError("Manifest publication metadata is missing")

    editions = manifest.get("editions")
    if not isinstance(editions, list):
        raise ValueError("Manifest editions must be a list")

    seen = set()
    retained = []
    removed = []
    target = None

    for entry in editions:
        if not isinstance(entry, dict):
            raise ValueError("Every edition must be an object")

        edition_id = entry.get("editionId")
        if not isinstance(edition_id, str):
            raise ValueError("Every edition needs a date editionId")

        entry_date = date.fromisoformat(edition_id)
        if entry_date.isoformat() != edition_id or edition_id in seen:
            raise ValueError("Edition IDs must be unique YYYY-MM-DD dates")

        seen.add(edition_id)
        if entry_date > today:
            raise ValueError("Manifest contains a future edition")
        if entry_date < oldest:
            removed.append(edition_id)
            continue

        retained.append(entry)
        if edition_id == context["episode_date"]:
            target = entry

    if target is None:
        target = {
            "editionId": context["episode_date"],
            "topics": [],
            "briefing": None,
            "episode": None,
        }
        retained.append(target)

    filename = f"briefing-{context['run_id']}.md"
    target["briefing"] = {
        "status": "published",
        "title": metadata["title"],
        "summary": metadata["summary"],
        "publishedAt": published_at,
        "markdownUrl": f"briefings/{filename}",
        "takeaways": [],
        "sources": [],
    }

    manifest["editions"] = sorted(
        retained, key=lambda entry: entry["editionId"], reverse=True
    )
    manifest["generatedAt"] = published_at
    return manifest, sorted(removed), filename


def empty_manifest():
    return {
        "schemaVersion": 1,
        "isSampleContent": False,
        "publication": {
            "name": "Market Intelligence Podcast",
            "description": "Daily financial briefings and market conversations.",
            "timeZone": "America/New_York",
            "hosts": ["Arthur Bennett", "Jack Carter"],
        },
        "editions": [],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--manifest",
        type=Path,
        help="Existing real publication manifest; omit for the first publication.",
    )
    args = parser.parse_args()

    inputs = json.loads(
        (args.run_dir / "inputs.json").read_text(encoding="utf-8")
    )
    context = inputs["run_context"]
    original = (args.run_dir / "briefing.md").read_bytes()
    base = (
        json.loads(args.manifest.read_text(encoding="utf-8"))
        if args.manifest else empty_manifest()
    )
    published_at = datetime.now(TIMEZONE).replace(microsecond=0).isoformat()
    manifest, removed, filename = prepare_manifest(
        base, context, original.decode("utf-8"), published_at
    )

    # Refuse to overwrite an existing preparation.
    args.output.mkdir(parents=True, exist_ok=False)
    content = args.output / "content"
    briefings = content / "briefings"
    briefings.mkdir(parents=True)

    # Preserve the original Markdown bytes.
    (briefings / filename).write_bytes(original)
    (content / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (args.output / "preparation.json").write_text(
        json.dumps({
            "run_id": context["run_id"],
            "prepared_at": published_at,
            "retention_days": 14,
            "removed_edition_ids": removed,
            "upload_order": [
                f"content/briefings/{filename}",
                "content/manifest.json",
            ],
            "note": "Local preparation only. No remote files deleted or uploaded.",
        }, indent=2) + "\n",
        encoding="utf-8",
    )

    print("Prepared:", args.output)
    print("Editions removed from candidate manifest:", removed)
    print("No AWS calls, uploads or deletions performed.")


if __name__ == "__main__":
    main()