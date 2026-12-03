"""Offline tests. No AWS client or network connection is created."""

from copy import deepcopy
from io import BytesIO
import json
import unittest
from unittest.mock import Mock

from botocore.exceptions import ClientError

from cloud.publication_storage import (
    MANIFEST_KEY,
    PublicationConflict,
    S3PublicationStorage,
)


def s3_error(status):
    return ClientError(
        {
            "Error": {"Code": str(status), "Message": "Test error"},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        "TestOperation",
    )


class PublicationStorageTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.storage = S3PublicationStorage(
            bucket="test-bucket",
            client=self.client,
        )
        self.manifest = {
            "schemaVersion": 1,
            "isSampleContent": False,
            "publication": {"name": "Market Intelligence Podcast"},
            "editions": [],
        }
        self.content = b"# Briefing\r\n\r\nExact original bytes.\r\n"

    def existing_object(self, content, etag='"version-one"'):
        self.client.get_object.return_value = {
            "Body": BytesIO(content),
            "ETag": etag,
        }

    def preserve(self):
        return self.storage.preserve_briefing(
            run_id="2026-12-01-002",
            content=self.content,
        )

    def test_reads_manifest_and_matching_etag_together(self):
        self.existing_object(json.dumps(self.manifest).encode())
        manifest, etag = self.storage.read_manifest()
        self.assertEqual(manifest, self.manifest)
        self.assertEqual(etag, '"version-one"')
        self.client.get_object.assert_called_once_with(
            Bucket="test-bucket", Key=MANIFEST_KEY
        )

    def test_missing_manifest_is_not_reinitialized(self):
        self.client.get_object.side_effect = s3_error(404)
        with self.assertRaises(ClientError):
            self.storage.read_manifest()
        self.client.put_object.assert_not_called()

    def test_creates_briefing_conditionally_with_exact_bytes(self):
        self.assertEqual(self.preserve(), "created")
        args = self.client.put_object.call_args.kwargs
        self.assertEqual(args["Body"], self.content)
        self.assertEqual(args["IfNoneMatch"], "*")
        self.assertEqual(args["CacheControl"], "no-store")
        self.assertEqual(
            args["Key"],
            "published/content/briefings/briefing-2026-12-01-002.md",
        )

    def test_identical_existing_briefing_is_safe_to_repeat(self):
        self.client.put_object.side_effect = s3_error(412)
        self.existing_object(self.content)
        self.assertEqual(self.preserve(), "unchanged")
        self.client.put_object.assert_called_once()

    def test_different_existing_briefing_is_rejected(self):
        self.client.put_object.side_effect = s3_error(412)
        self.existing_object(b"Different report")
        with self.assertRaisesRegex(ValueError, "differs"):
            self.preserve()
        self.client.put_object.assert_called_once()

    def test_manifest_update_uses_original_etag(self):
        original = deepcopy(self.manifest)
        self.storage.replace_manifest(
            manifest=self.manifest,
            expected_etag='"version-one"',
        )
        args = self.client.put_object.call_args.kwargs
        self.assertEqual(args["IfMatch"], '"version-one"')
        self.assertEqual(args["Key"], MANIFEST_KEY)
        self.assertEqual(json.loads(args["Body"]), self.manifest)
        self.assertEqual(self.manifest, original)

    def test_manifest_conflicts_stop_without_retry(self):
        for status in (409, 412):
            with self.subTest(status=status):
                self.client.put_object.reset_mock()
                self.client.put_object.side_effect = s3_error(status)
                with self.assertRaises(PublicationConflict):
                    self.storage.replace_manifest(
                        manifest=self.manifest,
                        expected_etag='"version-one"',
                    )
                self.client.put_object.assert_called_once()

    def test_access_errors_propagate(self):
        self.client.put_object.side_effect = s3_error(403)
        with self.assertRaises(ClientError):
            self.preserve()
        self.client.get_object.assert_not_called()

    def test_sample_manifest_is_rejected_before_write(self):
        self.manifest["isSampleContent"] = True
        with self.assertRaises(ValueError):
            self.storage.replace_manifest(
                manifest=self.manifest,
                expected_etag='"version-one"',
            )
        self.client.put_object.assert_not_called()

    def test_unsafe_run_id_is_rejected_before_write(self):
        with self.assertRaises(ValueError):
            self.storage.preserve_briefing(
                run_id="../manifest",
                content=self.content,
            )
        self.client.put_object.assert_not_called()


if __name__ == "__main__":
    unittest.main()