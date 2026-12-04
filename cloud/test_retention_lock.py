"""Offline checks for cleanup lock contention, expiry, and release."""

import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import timedelta
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError

from cloud.retention import cleanup_lock, executor, preview
from cloud.test_retention_preview import NOW


def error(status):
    return ClientError({
        "Error": {"Code": str(status), "Message": "Test error"},
        "ResponseMetadata": {"HTTPStatusCode": status},
    }, "TestOperation")


class CleanupLockTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.put_object.return_value = {"ETag": '"new-owner"'}

    def previous(self, expires):
        self.client.get_object.return_value = {
            "ETag": '"old-owner"',
            "Body": io.BytesIO(json.dumps({
                "schema_version": 1, "owner_token": "a" * 32,
                "expires_at": expires.isoformat(),
            }).encode()),
        }

    def acquire(self, remaining=300_000):
        return cleanup_lock.acquire_lock(
            self.client, runtime_remaining_ms=remaining, now=NOW,
        )

    def test_initial_acquisition_is_conditional(self):
        self.assertEqual(self.acquire(), '"new-owner"')
        request = self.client.put_object.call_args.kwargs
        self.assertEqual(request["IfNoneMatch"], "*")
        self.assertNotIn("IfMatch", request)
        self.assertEqual(request["Key"], cleanup_lock.LOCK_KEY)

    def test_live_lock_skips_without_overwriting(self):
        self.client.put_object.side_effect = error(412)
        self.previous(NOW + timedelta(minutes=5))
        self.assertIsNone(self.acquire())
        self.assertEqual(self.client.put_object.call_count, 1)
        self.client.delete_object.assert_not_called()

    def test_expired_lock_uses_observed_etag(self):
        self.client.put_object.side_effect = [error(412), {"ETag": '"new-owner"'}]
        self.previous(NOW - timedelta(seconds=1))
        self.assertEqual(self.acquire(), '"new-owner"')
        request = self.client.put_object.call_args.kwargs
        self.assertEqual(request["IfMatch"], '"old-owner"')
        self.assertNotIn("IfNoneMatch", request)

    def test_expired_lock_contender_loses_without_retrying(self):
        self.client.put_object.side_effect = [error(412), error(412)]
        self.previous(NOW - timedelta(seconds=1))
        self.assertIsNone(self.acquire())
        self.assertEqual(self.client.put_object.call_count, 2)

    def test_concurrent_creation_conflict_skips(self):
        self.client.put_object.side_effect = error(409)
        self.assertIsNone(self.acquire())
        self.client.get_object.assert_not_called()

    def test_disappearing_lock_skips_without_retrying(self):
        self.client.put_object.side_effect = error(412)
        self.client.get_object.side_effect = error(404)
        self.assertIsNone(self.acquire())
        self.assertEqual(self.client.put_object.call_count, 1)

    def test_access_error_propagates(self):
        self.client.put_object.side_effect = error(403)
        with self.assertRaises(ClientError):
            self.acquire()
        self.assertEqual(self.client.put_object.call_count, 1)

    def test_lease_outlasts_remaining_lambda_budget(self):
        from datetime import datetime
        for remaining in (300_000, 900_000):
            self.acquire(remaining)
            document = json.loads(self.client.put_object.call_args.kwargs["Body"])
            expires = datetime.fromisoformat(document["expires_at"])
            self.assertGreaterEqual((expires - NOW).total_seconds(), remaining / 1000 + 120)

    def test_invalid_existing_lock_is_not_overwritten(self):
        self.client.put_object.side_effect = error(412)
        self.client.get_object.return_value = {
            "ETag": '"old-owner"', "Body": io.BytesIO(b'{}'),
        }
        with self.assertRaisesRegex(RuntimeError, "Unexpected cleanup lock"):
            self.acquire()
        self.assertEqual(self.client.put_object.call_count, 1)

    def test_release_uses_specific_owner_etag(self):
        self.assertTrue(cleanup_lock.release_lock(self.client, '"mine"'))
        self.client.delete_object.assert_called_once_with(
            Bucket=preview.BUCKET, Key=cleanup_lock.LOCK_KEY, IfMatch='"mine"',
        )

    def test_release_does_not_remove_replacement(self):
        self.client.delete_object.side_effect = error(412)
        with redirect_stdout(io.StringIO()):
            self.assertFalse(cleanup_lock.release_lock(self.client, '"mine"'))
        self.assertEqual(self.client.delete_object.call_count, 1)


class CleanupHandlerLockTests(unittest.TestCase):
    def invoke(self, *, dry_run, lease='"mine"', cleanup_error=None):
        client, workflow, context = Mock(), Mock(), Mock()
        context.get_remaining_time_in_millis.return_value = 300_000
        with (
            patch.object(preview, "BASELINE") as baseline,
            patch.object(executor.boto3, "client", side_effect=[client, workflow]),
            patch.object(executor, "acquire_lock", return_value=lease) as acquire,
            patch.object(executor, "release_lock") as release,
            patch.object(executor, "run_cleanup", side_effect=cleanup_error) as cleanup,
            redirect_stdout(io.StringIO()),
        ):
            baseline.read_text.return_value = '{}'
            cleanup.return_value = {"status": "completed", "deleted_count": 0}
            event = {"dry_run": dry_run, "confirm_deletion": True}
            if cleanup_error:
                with self.assertRaisesRegex(RuntimeError, "cleanup failed"):
                    executor.lambda_handler(event, context)
                result = None
            else:
                result = executor.lambda_handler(event, context)
        return result, client, acquire, release, cleanup

    def test_preview_does_not_acquire_or_release_lock(self):
        _, _, acquire, release, cleanup = self.invoke(dry_run=True)
        acquire.assert_not_called()
        release.assert_not_called()
        self.assertFalse(cleanup.call_args.kwargs["apply"])

    def test_busy_lock_skips_cleanup(self):
        result, _, _, release, cleanup = self.invoke(dry_run=False, lease=None)
        self.assertEqual(result["status"], "skipped_cleanup_locked")
        cleanup.assert_not_called()
        release.assert_not_called()

    def test_live_cleanup_releases_owned_lock(self):
        _, client, acquire, release, cleanup = self.invoke(dry_run=False)
        acquire.assert_called_once_with(client, runtime_remaining_ms=300_000)
        release.assert_called_once_with(client, '"mine"')
        self.assertTrue(cleanup.call_args.kwargs["apply"])

    def test_cleanup_error_still_releases_owned_lock(self):
        _, client, _, release, _ = self.invoke(
            dry_run=False, cleanup_error=RuntimeError("cleanup failed"),
        )
        release.assert_called_once_with(client, '"mine"')


if __name__ == "__main__":
    unittest.main()
