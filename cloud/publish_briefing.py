"""Preview or publish an accepted briefing. Never generate or delete."""

import argparse
import json
from pathlib import Path
import re

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from cloud.acceptance import build_briefing_acceptance
from cloud.briefing_publication import publish_briefing
from cloud.publication_storage import S3PublicationStorage
from cloud.run_context import validate_run_context
from cloud.storage import S3RunStorage
from cloud.text_generation import validate_completed_briefing


class LocalBriefingEvidence:
    """Validate local response evidence and expose the cloud reader contract."""

    def __init__(self, *, folder, run_id):
        folder = Path(folder)

        def read_json(name):
            return json.loads(
                (folder / name).read_text(encoding="utf-8")
            )

        inputs = read_json("inputs.json")
        context = validate_run_context(inputs["run_context"])
        if context["run_id"] != run_id:
            raise ValueError("Local run identity differs from --run-id")

        reference = read_json("response_id.json")
        response = read_json("response.json")
        request = read_json("request.json")

        response_id = reference.get("response_id")
        if not isinstance(response_id, str) or not response_id.strip():
            raise ValueError("Local response reference is missing")
        if response.get("id") != response_id:
            raise ValueError("Local response ID differs from its reference")
        if response.get("model") != request.get("model"):
            raise ValueError("Local response model differs from its request")

        result = validate_completed_briefing(response, context)
        original = (folder / "briefing.md").read_bytes()
        if original != result["briefing"]["briefing_markdown"].encode("utf-8"):
            raise ValueError("Local Markdown differs from validated response")

        acceptance = build_briefing_acceptance(
            run_context=context,
            validated_result=result,
        )
        self.run_id = run_id
        self.markdown = original.decode("utf-8")
        self.records = {
            "inputs.json": {
                **inputs,
                "model": result["model"],
            },
            "briefing_response_id.json": {
                "run_id": run_id,
                "response_id": response_id,
            },
            "briefing_validation.json": {
                "run_id": run_id,
                "response_id": response_id,
                "status": "validated",
                "source_count": len(result["sources"]),
            },
            "carry_forward.json": read_json("carry_forward.json"),
            "briefing_sources.json": result["sources"],
            "briefing_acceptance.json": acceptance,
        }

    def read_json(self, run_id, name):
        if run_id != self.run_id:
            raise ValueError("Unexpected local run")
        # Return independent objects, like reading JSON from storage.
        return json.loads(json.dumps(self.records[name]))

    def read_text(self, run_id, name):
        if run_id != self.run_id or name != "briefing.md":
            raise ValueError("Unexpected local artifact")
        return self.markdown


class ReadOnlyClient:
    """Expose GET only, so preview code cannot issue S3 writes."""

    def __init__(self, client):
        self._client = client

    def get_object(self, **kwargs):
        return self._client.get_object(**kwargs)


class PreviewPublicationStorage(S3PublicationStorage):
    def __init__(self, *, bucket, client):
        super().__init__(bucket=bucket, client=ReadOnlyClient(client))
        self.candidate_manifest = None

    def preserve_briefing(self, *, run_id, content):
        if not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{3}", run_id
        ):
            raise ValueError("Invalid run ID")
        if not isinstance(content, bytes):
            raise TypeError("Briefing content must be bytes")
        content.decode("utf-8")

        key = f"published/content/briefings/briefing-{run_id}.md"
        try:
            existing, _ = self._read(key)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") != "NoSuchKey":
                raise
            return "would_create"

        if existing != content:
            raise ValueError(
                f"Existing published briefing differs: {key}"
            )
        return "unchanged"

    def replace_manifest(self, *, manifest, expected_etag):
        self._validate_manifest(manifest)
        if not isinstance(expected_etag, str) or not expected_etag.strip():
            raise ValueError("Manifest ETag is required")
        self.candidate_manifest = manifest
        return "would_update"


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--region", default="us-east-2")
    parser.add_argument("--profile")
    parser.add_argument(
        "--local-run-dir",
        type=Path,
        help="Validate an existing local trial instead of cloud acceptance.",
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="Perform conditional uploads. Default is read-only preview.",
    )
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    if not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{3}", args.run_id
    ):
        parser.error("--run-id must use YYYY-MM-DD-NNN")

    # Validate local evidence before initializing AWS dependencies.
    local = None
    if args.local_run_dir is not None:
        local = LocalBriefingEvidence(
            folder=args.local_run_dir,
            run_id=args.run_id,
        )

    session = boto3.Session(
        profile_name=args.profile,
        region_name=args.region,
    )
    client = session.client(
        "s3",
        config=Config(retries={"total_max_attempts": 1}),
    )

    if args.publish:
        # Fail before uploading Markdown if this SDK lacks conditional PUTs.
        members = client.meta.service_model.operation_model(
            "PutObject"
        ).input_shape.members
        if not {"IfMatch", "IfNoneMatch"} <= set(members):
            raise RuntimeError(
                "Installed boto3/botocore lacks conditional PUT support"
            )
        publication = S3PublicationStorage(
            bucket=args.bucket, client=client
        )
    else:
        publication = PreviewPublicationStorage(
            bucket=args.bucket, client=client
        )

    runs = local if local is not None else S3RunStorage(
        bucket=args.bucket,
        client=ReadOnlyClient(client),
    )
    result = publish_briefing(
        run_id=args.run_id,
        run_storage=runs,
        publication_storage=publication,
    )
    result["mode"] = "publish" if args.publish else "preview"
    result["evidence_source"] = "local" if local is not None else "cloud"

    if not args.publish and publication.candidate_manifest is not None:
        result["candidate_manifest"] = publication.candidate_manifest

    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()