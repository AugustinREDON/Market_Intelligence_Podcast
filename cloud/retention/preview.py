"""Preview retention decisions. No uploads, deletions, or generation."""

import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import boto3
from botocore.config import Config

from cloud.acceptance import load_accepted_briefing
from cloud.publish_episode import load_verified_episode
from cloud.storage import S3RunStorage


ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "cloud/retention/protected-baseline.json"
OUTPUT = ROOT / "local_runs/retention/preview.json"
BUCKET = "mip-storage-340015815972-us-east-2"

RUN_ID = r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{3}"
RUN_KEY = re.compile(rf"runs/({RUN_ID})/.+")
BRIEFING_KEY = re.compile(
    rf"published/content/briefings/briefing-({RUN_ID})\.md"
)
EPISODE_KEY = re.compile(
    rf"published/content/episodes/({RUN_ID})/"
    rf"[0-9a-f]{{32}}/episode-({RUN_ID})\.mp3"
)


def object_record(item):
    return {
        "key": item["Key"],
        "etag": item["ETag"],
        "bytes": item["Size"],
        "last_modified": item["LastModified"].isoformat(),
    }


def object_run_id(key):
    for pattern in (RUN_KEY, BRIEFING_KEY, EPISODE_KEY):
        match = pattern.fullmatch(key)
        if match:
            if pattern is EPISODE_KEY and match[1] != match[2]:
                raise ValueError(f"Conflicting episode identities: {key}")
            date.fromisoformat(match[1][:10])
            return match[1]
    return None


def build_plan(*, client, baseline, now=None):
    """Compute a read-only plan using the supplied AWS client."""
    if (
        baseline.get("schema_version") != 1
        or baseline.get("bucket") != BUCKET
    ):
        raise ValueError("Unexpected retention baseline")

    captured = datetime.fromisoformat(baseline["captured_at"])
    if captured.utcoffset() is None:
        raise ValueError("Baseline timestamp requires a timezone")

    protected_keys = set(baseline["protected_keys"])
    protected_prefixes = set(baseline["protected_run_prefixes"])

    if any(
        not re.fullmatch(rf"runs/{RUN_ID}/", prefix)
        for prefix in protected_prefixes
    ):
        raise ValueError("Unexpected protected run prefix")

    now = now if now is not None else datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo("America/Toronto")).date()
    oldest_date = today - timedelta(days=13)
    minimum_object_age = now - timedelta(days=14)

    storage = S3RunStorage(bucket=BUCKET, client=client)

    objects = {}
    grouped = defaultdict(list)
    source_runs = set()

    for page in client.get_paginator("list_objects_v2").paginate(
        Bucket=BUCKET
    ):
        for item in page.get("Contents", []):
            key = item["Key"]
            objects[key] = item
            run_id = object_run_id(key)
            if run_id:
                grouped[run_id].append(item)
            match = RUN_KEY.fullmatch(key)
            if match:
                source_runs.add(match[1])

    new_runs = sorted(
        run_id for run_id in grouped
        if f"runs/{run_id}/" not in protected_prefixes
    )

    # Verify the newest accepted briefing before protecting continuity.
    accepted_runs = sorted(
        run_id for run_id in source_runs
        if run_id[:10] <= today.isoformat()
        and f"runs/{run_id}/briefing_acceptance.json" in objects
    )
    if not accepted_runs:
        raise ValueError("No accepted briefing found; planning stopped")

    latest_prior = accepted_runs[-1]
    accepted = load_accepted_briefing(
        run_id=latest_prior,
        storage=storage,
    )
    if "continuity" not in accepted["acceptance"]["eligible_uses"]:
        raise ValueError("Latest accepted briefing cannot provide continuity")

    # Existing test runs are exempt and do not consume monthly selections.
    monthly = {}
    for run_id in reversed(new_runs):
        month = run_id[:7]
        if month in monthly or run_id[:10] > today.isoformat():
            continue
        marker = f"runs/{run_id}/audio_completion_result.json"
        if marker not in objects:
            continue

        completion = storage.read_json(
            run_id, "audio_completion_result.json"
        )
        if completion.get("status") != "audio_completion_verified":
            continue

        # Recheck actual content and audio hashes, not just marker existence.
        load_verified_episode(run_id=run_id, storage=storage)
        monthly[month] = run_id

    response = client.get_object(
        Bucket=BUCKET,
        Key="published/content/manifest.json",
    )
    with response["Body"] as body:
        manifest = json.load(body)

    referenced_runs = set()
    referenced_keys = {"published/content/manifest.json"}

    for edition in manifest["editions"]:
        for section, field in (
            ("briefing", "markdownUrl"),
            ("episode", "audioUrl"),
        ):
            url = (edition.get(section) or {}).get(field)
            if url:
                key = f"published/content/{url}"
                run_id = object_run_id(key)
                if not run_id:
                    raise ValueError(f"Unrecognized published URL: {url}")
                referenced_keys.add(key)
                referenced_runs.add(run_id)

    monthly_runs = set(monthly.values())
    candidates = []
    decisions = []

    for run_id in new_runs:
        items = grouped[run_id]
        reasons = []

        if date.fromisoformat(run_id[:10]) >= oldest_date:
            reasons.append("within_recent_calendar_window")
        if max(item["LastModified"] for item in items) >= minimum_object_age:
            reasons.append("run_has_objects_less_than_14_days_old")
        if run_id in monthly_runs:
            reasons.append("monthly_verified_edition")
        if run_id == latest_prior:
            reasons.append("latest_accepted_prior_state")
        if run_id in referenced_runs:
            reasons.append("referenced_by_website")

        eligible = []
        if not reasons:
            for item in items:
                key = item["Key"]
                protected = (
                    key in protected_keys
                    or key in referenced_keys
                    or any(key.startswith(p) for p in protected_prefixes)
                    or item["LastModified"] <= captured
                )
                if not protected:
                    eligible.append({
                        "key": key,
                        "etag": item["ETag"],
                        "bytes": item["Size"],
                        "last_modified": item["LastModified"].isoformat(),
                    })

        candidates.extend(eligible)
        decisions.append({
            "run_id": run_id,
            "keep_reasons": reasons,
            "candidate_object_count": len(eligible),
        })

    candidate_runs = {object_run_id(entry["key"]) for entry in candidates}
    report = {
        "manifest_etag": response.get("ETag"),
        "run_snapshots": {
            run_id: [object_record(item) for item in grouped[run_id]]
            for run_id in sorted(candidate_runs)
        },
        "mode": "read_only_preview",
        "generated_at": now.isoformat(),
        "baseline_captured_at": baseline["captured_at"],
        "protected_existing_keys": len(protected_keys),
        "protected_existing_run_folders": len(protected_prefixes),
        "latest_accepted_prior_run": latest_prior,
        "monthly_selections": monthly,
        "new_run_decisions": decisions,
        "candidate_object_count": len(candidates),
        "candidate_mib": round(
            sum(item["bytes"] for item in candidates) / 1024**2, 2
        ),
        "candidate_objects": candidates,
    }

    return report


def main():
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    session = boto3.Session(
        profile_name="mip_generate_text",
        region_name="us-east-2",
    )
    client = session.client(
        "s3",
        config=Config(retries={"total_max_attempts": 1}),
    )
    report = build_plan(client=client, baseline=baseline)

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    summary = {
        key: value for key, value in report.items()
        if key not in {"candidate_objects", "run_snapshots"}
    }
    print(json.dumps(summary, indent=2))
    print(f"Full preview: {OUTPUT}")
    print("No S3 objects changed or deleted.")


if __name__ == "__main__":
    main()
