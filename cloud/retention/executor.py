"""Execute a freshly computed retention plan. Preview is the default."""

import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import boto3
from botocore.config import Config

from cloud.retention import preview
from cloud.retention.cleanup_lock import acquire_lock, release_lock


WORKFLOW_ARN = (
    "arn:aws:states:us-east-2:340015815972:"
    "stateMachine:mip-text-pipeline"
)
MANIFEST_KEY = "published/content/manifest.json"


class RetentionConflict(RuntimeError):
    """Stop when storage or workflow state differs from the plan."""


def pipeline_running(client):
    response = client.list_executions(
        stateMachineArn=WORKFLOW_ARN,
        statusFilter="RUNNING",
        maxResults=1,
    )
    return bool(response["executions"])


def snapshot_run(client, run_id):
    items = {}
    prefixes = (
        f"runs/{run_id}/",
        f"published/content/episodes/{run_id}/",
        f"published/content/briefings/briefing-{run_id}.md",
    )
    for prefix in prefixes:
        pages = client.get_paginator("list_objects_v2").paginate(
            Bucket=preview.BUCKET, Prefix=prefix,
        )
        for page in pages:
            for item in page.get("Contents", []):
                if preview.object_run_id(item["Key"]) == run_id:
                    items[item["Key"]] = preview.object_record(item)
    return [items[key] for key in sorted(items)]


def check_candidate(entry, *, plan, baseline, now):
    key = entry["key"]
    run_id = preview.object_run_id(key)
    protected_runs = set(plan["monthly_selections"].values())
    protected_runs.add(plan["latest_accepted_prior_run"])
    for decision in plan["new_run_decisions"]:
        if decision["keep_reasons"]:
            protected_runs.add(decision["run_id"])

    if (
        run_id is None
        or run_id in protected_runs
        or key in baseline["protected_keys"]
        or any(key.startswith(p) for p in baseline["protected_run_prefixes"])
    ):
        raise RetentionConflict(f"Protected or unrecognized candidate: {key}")

    modified = datetime.fromisoformat(entry["last_modified"])
    captured = datetime.fromisoformat(baseline["captured_at"])
    oldest = now.astimezone(ZoneInfo("America/Toronto")).date() - timedelta(days=13)
    if (
        modified.utcoffset() is None
        or modified <= captured
        or modified >= now - timedelta(days=14)
        or date.fromisoformat(run_id[:10]) >= oldest
        or not isinstance(entry["etag"], str)
        or entry["etag"] in {"", "*"}
    ):
        raise RetentionConflict(f"Candidate is too recent or invalid: {key}")


def run_cleanup(
    *, client, workflow_client, baseline, apply=False,
    now=None, remaining_time=None,
):
    """Never execute a saved plan; compute eligibility again for this call."""
    if type(apply) is not bool:
        raise ValueError("apply must be a boolean")
    now = now if now is not None else datetime.now(timezone.utc)

    if apply and pipeline_running(workflow_client):
        return {"status": "skipped_active_pipeline", "deleted_count": 0}

    plan = preview.build_plan(client=client, baseline=baseline, now=now)
    summary = {
        key: value for key, value in plan.items()
        if key not in {"candidate_objects", "run_snapshots"}
    }
    if not apply:
        return {**summary, "status": "preview", "deleted_count": 0}

    members = client.meta.service_model.operation_model(
        "DeleteObject"
    ).input_shape.members
    if "IfMatch" not in members:
        raise RuntimeError("AWS SDK does not support conditional deletion")

    versioning = client.get_bucket_versioning(Bucket=preview.BUCKET)
    if versioning.get("Status") is not None:
        raise RuntimeError("Bucket versioning changed; review retention first")
    if not isinstance(plan["manifest_etag"], str) or not plan["manifest_etag"]:
        raise RetentionConflict("Manifest ETag is missing")

    grouped = defaultdict(list)
    for entry in plan["candidate_objects"]:
        check_candidate(entry, plan=plan, baseline=baseline, now=now)
        grouped[preview.object_run_id(entry["key"])].append(entry)

    deleted = []

    def result(status):
        return {
            **summary, "status": status,
            "deleted_count": len(deleted), "deleted_keys": deleted,
        }

    for run_id, entries in sorted(grouped.items()):
        if remaining_time is not None and remaining_time() < 20_000:
            return result("stopped_time_budget")
        expected = sorted(plan["run_snapshots"][run_id], key=lambda e: e["key"])
        if snapshot_run(client, run_id) != expected:
            raise RetentionConflict(f"Run inventory changed: {run_id}")

        for entry in entries:
            if remaining_time is not None and remaining_time() < 20_000:
                return result("stopped_time_budget")
            if pipeline_running(workflow_client):
                return result("stopped_active_pipeline")
            manifest = client.head_object(Bucket=preview.BUCKET, Key=MANIFEST_KEY)
            if manifest["ETag"] != plan["manifest_etag"]:
                raise RetentionConflict("Website manifest changed")

            head = client.head_object(Bucket=preview.BUCKET, Key=entry["key"])
            if (
                head["ETag"] != entry["etag"]
                or head["ContentLength"] != entry["bytes"]
                or head["LastModified"].isoformat() != entry["last_modified"]
            ):
                raise RetentionConflict(f"Object changed: {entry['key']}")

            # Do not retry errors or replace the specific ETag with '*'.
            client.delete_object(
                Bucket=preview.BUCKET, Key=entry["key"], IfMatch=entry["etag"],
            )
            deleted.append(entry["key"])
            print(json.dumps({"retention_deleted_key": entry["key"]}), flush=True)

    return result("cleanup_completed")


def lambda_handler(event, context):
    dry_run = event.get("dry_run", True)
    if type(dry_run) is not bool:
        raise ValueError("dry_run must be a boolean")
    if not dry_run and event.get("confirm_deletion") is not True:
        raise ValueError("Live cleanup requires confirm_deletion=true")

    config = Config(
        retries={"total_max_attempts": 1}, connect_timeout=5, read_timeout=15,
    )
    baseline = json.loads(preview.BASELINE.read_text(encoding="utf-8"))
    client = boto3.client("s3", region_name="us-east-2", config=config)
    workflow_client = boto3.client(
        "stepfunctions", region_name="us-east-2", config=config,
    )
    lease = None
    if not dry_run:
        lease = acquire_lock(
            client,
            runtime_remaining_ms=context.get_remaining_time_in_millis(),
        )
        if lease is None:
            result = {"status": "skipped_cleanup_locked", "deleted_count": 0}
            print(json.dumps(result), flush=True)
            return result

    try:
        result = run_cleanup(
            client=client, workflow_client=workflow_client,
            baseline=baseline, apply=not dry_run,
            remaining_time=context.get_remaining_time_in_millis,
        )
    finally:
        if lease is not None:
            release_lock(client, lease)
    print(json.dumps(result), flush=True)
    return result
