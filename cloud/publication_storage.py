"""Conditional storage operations for website publication."""

import json
import re

from botocore.exceptions import ClientError


MANIFEST_KEY = "published/content/manifest.json"


class PublicationConflict(RuntimeError):
    """Publication must be rebuilt from the current manifest."""


def _status(error):
    return error.response.get(
        "ResponseMetadata", {}
    ).get("HTTPStatusCode")


class S3PublicationStorage:
    def __init__(self, *, bucket, client):
        if not isinstance(bucket, str) or not bucket.strip():
            raise ValueError("A publication bucket is required")
        self.bucket = bucket
        self.client = client

    def _read(self, key):
        response = self.client.get_object(
            Bucket=self.bucket,
            Key=key,
        )
        with response["Body"] as stream:
            content = stream.read()
        return content, response.get("ETag")

    def read_manifest(self):
        """Require an existing real manifest; propagate missing/access errors."""
        content, etag = self._read(MANIFEST_KEY)
        manifest = json.loads(content.decode("utf-8"))

        self._validate_manifest(manifest)
        if not isinstance(etag, str) or not etag.strip():
            raise ValueError("Manifest response has no ETag")

        return manifest, etag

    @staticmethod
    def _validate_manifest(manifest):
        if not isinstance(manifest, dict):
            raise ValueError("Manifest must be an object")
        if manifest.get("schemaVersion") != 1:
            raise ValueError("Expected website manifest schemaVersion 1")
        if manifest.get("isSampleContent") is not False:
            raise ValueError("Publication requires a real manifest")
        if not isinstance(manifest.get("publication"), dict):
            raise ValueError("Manifest publication metadata is missing")
        if not isinstance(manifest.get("editions"), list):
            raise ValueError("Manifest editions must be a list")

    def preserve_briefing(self, *, run_id, content):
        """Create exact bytes, accept identical bytes, reject overwrites."""
        if not isinstance(run_id, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{3}", run_id
        ):
            raise ValueError("run_id must use YYYY-MM-DD-NNN")
        if not isinstance(content, bytes):
            raise TypeError("Briefing content must be bytes")

        # Reject invalid UTF-8 without normalizing the original bytes.
        content.decode("utf-8")
        key = f"published/content/briefings/briefing-{run_id}.md"

        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=content,
                ContentType="text/markdown; charset=utf-8",
                CacheControl="no-store",
                IfNoneMatch="*",
            )
        except ClientError as error:
            if _status(error) != 412:
                raise

            existing, _ = self._read(key)
            if existing != content:
                raise ValueError(
                    f"Existing published briefing differs: {key}"
                ) from error
            return "unchanged"

        return "created"

    def replace_manifest(self, *, manifest, expected_etag):
        """Write only against the manifest version previously read."""
        self._validate_manifest(manifest)
        if not isinstance(expected_etag, str) or not expected_etag.strip():
            raise ValueError("The previously read manifest ETag is required")

        content = (
            json.dumps(
                manifest,
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            ) + "\n"
        ).encode("utf-8")

        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=MANIFEST_KEY,
                Body=content,
                ContentType="application/json; charset=utf-8",
                CacheControl="no-store",
                IfMatch=expected_etag,
            )
        except ClientError as error:
            if _status(error) in {409, 412}:
                raise PublicationConflict(
                    "Manifest update conflicted. Read the current "
                    "manifest and rebuild publication before retrying."
                ) from error
            raise

        return "updated"