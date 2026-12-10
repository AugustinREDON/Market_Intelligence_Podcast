"""Verify, preview or publish an existing episode. Never start generation."""

import argparse
from datetime import datetime, timezone
import json
import re

import boto3
from botocore.config import Config

from cloud.acceptance import (
    json_sha256,
    load_accepted_briefing,
    load_accepted_script,
)
from cloud.audio_completion import read_audio_completion
from cloud.audio_handoff import validate_handoff
from cloud.audio_handoff_service import _load_startup_acknowledgement
from cloud.briefing_metadata import extract_briefing_metadata
from cloud.episode_publication import prepare_episode_manifest
from cloud.episode_storage import S3EpisodeStorage
from cloud.publish_briefing import ReadOnlyClient
from cloud.storage import S3RunStorage


def load_verified_episode(*, run_id, storage):
    """Recheck saved evidence without requiring an active worker lock."""
    script = load_accepted_script(run_id=run_id, storage=storage)
    briefing = load_accepted_briefing(run_id=run_id, storage=storage)

    if (
        briefing["run_context"] != script["run_context"]
        or json_sha256(briefing["acceptance"])
        != script["acceptance"]["briefing_acceptance_sha256"]
    ):
        raise ValueError("Episode briefing dependency changed")

    payload = validate_handoff(
        storage.read_json(run_id, "audio_handoff.json")
    )
    job = storage.read_json(run_id, "audio_job.json")

    if (
        payload["run_id"] != run_id
        or payload["bucket"] != storage.bucket
        or not isinstance(job, dict)
        or job.get("run_id") != run_id
        or job.get("bucket") != storage.bucket
        or job.get("region") != payload["region"]
        or json_sha256(job) != payload["job_sha256"]
        or script["acceptance"]["script_sha256"]
        != payload["script_sha256"]
    ):
        raise ValueError("Audio job differs from its accepted dependencies")

    # This helper checks saved startup evidence only. It neither acquires
    # ownership nor contacts EC2/SSM, and works after worker shutdown.
    startup = _load_startup_acknowledgement(storage, payload)
    completion = read_audio_completion(
        run_id=run_id,
        job=job,
        job_sha256=payload["job_sha256"],
        script_acceptance=script["acceptance"],
        startup_requested_at=startup["requested_at"],
        client=storage.client,
    )
    if completion["status"] != "audio_completion_verified":
        raise ValueError("Audio completion is not verified")

    saved = storage.read_json(run_id, "audio_completion_result.json")
    expected = {**payload, **completion, "startup": startup}
    if saved != expected:
        raise ValueError("Saved completion differs from freshly verified evidence")

    return {
        "run_context": briefing["run_context"],
        "briefing_markdown": briefing["briefing_markdown"],
        "completion": completion,
    }


def publish_episode(
    *, run_id, run_storage, publication_storage,
    publish=False, published_at=None,
):
    """Verify audio, preserve MP3, then conditionally update the manifest."""
    if type(publish) is not bool:
        raise TypeError("publish must be a boolean")

    verified = load_verified_episode(run_id=run_id, storage=run_storage)
    context = verified["run_context"]
    completion = verified["completion"]

    if context["prompt_version"] not in {"v2", "v3"}:  # Accepted publication versions
        raise ValueError(
            "Website publication requires v2 or v3; "
            "use --verify-only for historical evidence"
        )
    if published_at is None:
        published_at = (
            datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        )

    metadata = extract_briefing_metadata(verified["briefing_markdown"])
    base, etag = publication_storage.read_manifest()
    candidate, removed = prepare_episode_manifest(
        base, context, completion, metadata, published_at
    )

    audio_status = publication_storage.preserve_episode(
        run_id=run_id,
        attempt_id=completion["attempt_id"],
        artifact=completion["artifacts"]["render/episode.mp3"],
        preview=not publish,
    )

    changed = candidate != base
    manifest_status = "unchanged"
    if changed:
        if publish:
            manifest_status = publication_storage.replace_manifest(
                manifest=candidate,
                expected_etag=etag,
            )
        else:
            manifest_status = "would_update"

    result = {
        "run_id": run_id,
        "attempt_id": completion["attempt_id"],
        "mode": "publish" if publish else "preview",
        "audio_status": audio_status,
        "manifest_status": manifest_status,
        "removed_edition_ids": removed,
        "generation_requested": False,
    }
    if not publish and changed:
        result["candidate_manifest"] = candidate
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--region", default="us-east-2")
    parser.add_argument("--profile")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "--publish", action="store_true",
        help="Perform conditional uploads; default is read-only preview.",
    )
    actions.add_argument(
        "--verify-only", action="store_true",
        help="Verify historical evidence without preparing publication.",
    )
    args = parser.parse_args()

    if not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{3}", args.run_id
    ):
        parser.error("--run-id must use YYYY-MM-DD-NNN")

    session = boto3.Session(
        profile_name=args.profile,
        region_name=args.region,
    )
    client = session.client(
        "s3",
        config=Config(retries={"total_max_attempts": 1}),
    )
    reader = ReadOnlyClient(client)
    runs = S3RunStorage(bucket=args.bucket, client=reader)

    if args.verify_only:
        verified = load_verified_episode(run_id=args.run_id, storage=runs)
        completion = verified["completion"]
        result = {
            "mode": "verify_only",
            "run_id": args.run_id,
            "status": completion["status"],
            "attempt_id": completion["attempt_id"],
            "duration_seconds": completion["duration_seconds"],
            "generation_requested": False,
        }
    else:
        if args.publish:
            members = client.meta.service_model.operation_model(
                "PutObject"
            ).input_shape.members
            if not {"IfMatch", "IfNoneMatch"} <= set(members):
                raise RuntimeError("Installed SDK lacks conditional PUT support")

        publication = S3EpisodeStorage(
            bucket=args.bucket,
            client=client if args.publish else reader,
        )
        result = publish_episode(
            run_id=args.run_id,
            run_storage=runs,
            publication_storage=publication,
            publish=args.publish,
        )

    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()