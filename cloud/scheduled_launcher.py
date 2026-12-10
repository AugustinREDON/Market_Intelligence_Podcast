"""Launch one weekday MIP execution using verified prior state."""

import json
import re
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from cloud.acceptance import load_accepted_briefing
from cloud.storage import S3RunStorage


TIMEZONE = "America/Toronto"
BUCKET = "mip-storage-340015815972-us-east-2"
STATE_MACHINE_ARN = (
    "arn:aws:states:us-east-2:340015815972:"
    "stateMachine:mip-text-pipeline"
)
RUN_ID_PATTERN = r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{3}"


def parse_scheduled_time(value):
    if not isinstance(value, str):
        raise ValueError("scheduled_time must be a timestamp string")

    scheduled = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if scheduled.tzinfo is None:
        raise ValueError("scheduled_time must include a UTC offset")

    return scheduled


def build_run_context(scheduled_time):
    scheduled = parse_scheduled_time(scheduled_time)
    local = scheduled.astimezone(ZoneInfo(TIMEZONE))

    if local.weekday() >= 5:
        raise ValueError("Scheduled runs must fall on Monday–Friday")

    if (local.hour, local.minute, local.second, local.microsecond) != (
        6, 0, 0, 0
    ):
        raise ValueError("Scheduled time must be exactly 06:00 Toronto time")

    episode_date = local.date().isoformat()

    return {
        "run_id": f"{episode_date}-001",
        "episode_date": episode_date,
        "as_of_timestamp": local.isoformat(timespec="seconds"),
        "timezone": TIMEZONE,
        "prompt_version": "v3", #Change here for new prompt version
    }


def build_start_request(scheduled_time, prior_run_id):
    run_context = build_run_context(scheduled_time)

    if (
        not isinstance(prior_run_id, str)
        or not re.fullmatch(RUN_ID_PATTERN, prior_run_id)
    ):
        raise ValueError("An explicit YYYY-MM-DD-NNN prior_run_id is required")

    prior_date = date.fromisoformat(prior_run_id[:10])
    episode_date = date.fromisoformat(run_context["episode_date"])
    if prior_date >= episode_date:
        raise ValueError("Prior run must be dated before the new edition")

    payload = {
        "run_context": run_context,
        "model": "gpt-6.1-sol",
        "prior_run_id": prior_run_id,
        "confirm_paid_generation": True,
    }

    return {
        "stateMachineArn": STATE_MACHINE_ARN,
        "name": f"mip-{run_context['run_id']}",
        "input": json.dumps(payload, sort_keys=True, separators=(",", ":")),
    }


def select_prior_run_id(*, episode_date, storage):
    """Find acceptance records, then fully verify the newest prior run."""
    candidates = set()
    marker_pattern = re.compile(
        rf"runs/({RUN_ID_PATTERN})/briefing_acceptance\.json"
    )

    pages = storage.client.get_paginator("list_objects_v2").paginate(
        Bucket=storage.bucket,
        Prefix="runs/",
    )

    for page in pages:
        for item in page.get("Contents", []):
            match = marker_pattern.fullmatch(item["Key"])
            if match:
                run_id = match.group(1)
                if run_id[:10] < episode_date:
                    candidates.add(run_id)

    if not candidates:
        raise ValueError("No accepted prior briefing exists; launch stopped")

    # Latest date first; highest run sequence breaks same-date ties.
    prior_run_id = max(candidates)

    # Propagate validation/access errors instead of silently using stale state.
    accepted = load_accepted_briefing(
        run_id=prior_run_id,
        storage=storage,
    )

    if "continuity" not in accepted["acceptance"]["eligible_uses"]:
        raise ValueError("Selected prior briefing is not continuity-eligible")

    if accepted["run_context"]["episode_date"] >= episode_date:
        raise ValueError("Selected prior briefing is not from an earlier date")

    return prior_run_id


def validate_delivery(scheduled_time, now):
    age = (now - parse_scheduled_time(scheduled_time)).total_seconds()
    if not 0 <= age <= 300:
        raise ValueError("Delivery is early or more than five minutes late")


def lambda_handler(event, context):
    scheduled_time = event["scheduled_time"]
    run_context = build_run_context(scheduled_time)
    dry_run = event.get("dry_run", True)

    if not isinstance(dry_run, bool):
        raise ValueError("dry_run must be a boolean")

    if not dry_run:
        if event.get("confirm_paid_generation") is not True:
            raise ValueError(
                "Live launch requires confirm_paid_generation=true"
            )
        validate_delivery(scheduled_time, datetime.now(timezone.utc))

    import boto3
    from botocore.config import Config

    config = Config(retries={"total_max_attempts": 1})
    storage = S3RunStorage(
        bucket=BUCKET,
        client=boto3.client(
            "s3",
            region_name="us-east-2",
            config=config,
        ),
    )

    prior_run_id = select_prior_run_id(
        episode_date=run_context["episode_date"],
        storage=storage,
    )
    request = build_start_request(scheduled_time, prior_run_id)

    if dry_run:
        return {
            "status": "preview",
            "generation_requested": False,
            "request": request,
        }

    client = boto3.client(
        "stepfunctions",
        region_name="us-east-2",
        config=config,
    )

    # Recheck after reading prior documents so stale deliveries cannot launch.
    validate_delivery(scheduled_time, datetime.now(timezone.utc))

    try:
        response = client.start_execution(**request)
    except client.exceptions.ExecutionAlreadyExists:
        return {
            "status": "existing_execution_not_restarted",
            "execution_name": request["name"],
        }

    return {
        "status": "execution_start_accepted",
        "execution_arn": response["executionArn"],
        "prior_run_id": prior_run_id,
    }