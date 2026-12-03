"""Publish accepted outputs without starting generation."""

import os

import boto3
from botocore.config import Config

from cloud.briefing_publication import publish_briefing
from cloud.episode_storage import S3EpisodeStorage
from cloud.publish_briefing import ReadOnlyClient
from cloud.publish_episode import publish_episode
from cloud.storage import S3RunStorage


def publish_run(*, action, run_id):
    if action not in {"publish_briefing", "publish_episode"}:
        raise ValueError("Unsupported publication action")

    # Validate identity before creating an AWS client.
    S3RunStorage._key(run_id, "inputs.json")

    bucket = os.environ.get("MIP_S3_BUCKET")
    if not isinstance(bucket, str) or not bucket.strip():
        raise ValueError("MIP_S3_BUCKET must be configured")

    client = boto3.client(
        "s3",
        config=Config(
            retries={"total_max_attempts": 1},
            connect_timeout=5,
            read_timeout=30,
        ),
    )

    members = client.meta.service_model.operation_model(
        "PutObject"
    ).input_shape.members
    if not {"IfMatch", "IfNoneMatch"} <= set(members):
        raise RuntimeError("Installed SDK lacks conditional PUT support")

    runs = S3RunStorage(
        bucket=bucket,
        client=ReadOnlyClient(client),
    )
    publication = S3EpisodeStorage(bucket=bucket, client=client)

    if action == "publish_briefing":
        result = publish_briefing(
            run_id=run_id,
            run_storage=runs,
            publication_storage=publication,
        )
        status = "briefing_publication_completed"
    else:
        result = publish_episode(
            run_id=run_id,
            run_storage=runs,
            publication_storage=publication,
            publish=True,
        )
        status = "episode_publication_completed"

    return {
        **result,
        "status": status,
        "mode": "publish",
        "generation_requested": False,
    }