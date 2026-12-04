"""Coordinate cleanup invocations with conditional S3 writes."""

import json
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from botocore.exceptions import ClientError

from cloud.retention.preview import BUCKET


LOCK_KEY = "retention/control/cleanup-lock.json"


def status(error):
    return error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")


def checked_etag(value):
    if not isinstance(value, str) or value in {"", "*"}:
        raise RuntimeError("Cleanup lock ETag is missing or invalid")
    return value


def acquire_lock(client, *, runtime_remaining_ms, now=None):
    """Return the lease ETag, or None if another invocation owns the lock."""
    if type(runtime_remaining_ms) is not int or runtime_remaining_ms <= 0:
        raise ValueError("A positive Lambda time budget is required")
    now = now if now is not None else datetime.now(timezone.utc)
    lease_seconds = max(900, (runtime_remaining_ms + 999) // 1000 + 120)
    document = {
        "schema_version": 1,
        "owner_token": uuid4().hex,
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(seconds=lease_seconds)).isoformat(),
    }
    request = {
        "Bucket": BUCKET, "Key": LOCK_KEY,
        "Body": json.dumps(document, sort_keys=True).encode("utf-8"),
        "ContentType": "application/json", "CacheControl": "no-store",
    }

    try:
        response = client.put_object(**request, IfNoneMatch="*")
    except ClientError as error:
        if status(error) == 409:
            return None
        if status(error) != 412:
            raise
    else:
        return checked_etag(response.get("ETag"))

    try:
        previous = client.get_object(Bucket=BUCKET, Key=LOCK_KEY)
    except ClientError as error:
        if status(error) == 404:
            return None
        raise
    etag = checked_etag(previous.get("ETag"))
    with previous["Body"] as stream:
        raw = stream.read(8193)
    if len(raw) > 8192:
        raise RuntimeError("Cleanup lock document is too large")
    old = json.loads(raw)
    if (
        not isinstance(old, dict)
        or old.get("schema_version") != 1
        or not isinstance(old.get("owner_token"), str)
        or not re.fullmatch(r"[0-9a-f]{32}", old["owner_token"])
    ):
        raise RuntimeError("Unexpected cleanup lock document")
    expires = datetime.fromisoformat(old["expires_at"])
    if expires.utcoffset() is None:
        raise RuntimeError("Cleanup lock expiry needs a timezone")
    if expires > now:
        return None

    # An expired lock is replaced only if nobody changed it after our read.
    try:
        response = client.put_object(**request, IfMatch=etag)
    except ClientError as error:
        if status(error) in {404, 409, 412}:
            return None
        raise
    return checked_etag(response.get("ETag"))


def release_lock(client, etag):
    """Never remove a replacement lock owned by another invocation."""
    try:
        client.delete_object(
            Bucket=BUCKET, Key=LOCK_KEY, IfMatch=checked_etag(etag),
        )
    except ClientError as error:
        if status(error) in {404, 412}:
            print("Cleanup lock no longer matches; replacement left untouched.", flush=True)
            return False
        raise
    return True
