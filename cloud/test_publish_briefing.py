"""Offline checks for the publisher command's preview mode."""

from io import BytesIO
import unittest
from unittest.mock import Mock

from botocore.exceptions import ClientError

from cloud.publish_briefing import (
    PreviewPublicationStorage,
    build_parser,
)


class PublisherPreviewTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.storage = PreviewPublicationStorage(
            bucket="test-bucket", client=self.client
        )
        self.content = b"# Original report\n"

    def preserve(self):
        return self.storage.preserve_briefing(
            run_id="2026-12-01-002",
            content=self.content,
        )

    def fail_read(self, code, status):
        self.client.get_object.side_effect = ClientError(
            {
                "Error": {"Code": code},
                "ResponseMetadata": {"HTTPStatusCode": status},
            },
            "GetObject",
        )

    def test_preview_is_default(self):
        args = build_parser().parse_args([
            "--run-id", "2026-12-01-002",
            "--bucket", "test-bucket",
        ])
        self.assertFalse(args.publish)

    def test_preview_client_exposes_no_put(self):
        self.assertFalse(hasattr(self.storage.client, "put_object"))

    def test_missing_markdown_reports_proposed_upload(self):
        self.fail_read("NoSuchKey", 404)
        self.assertEqual(self.preserve(), "would_create")
        self.client.put_object.assert_not_called()

    def test_identical_markdown_is_unchanged(self):
        self.client.get_object.return_value = {
            "Body": BytesIO(self.content),
            "ETag": '"existing"',
        }
        self.assertEqual(self.preserve(), "unchanged")
        self.client.put_object.assert_not_called()

    def test_different_markdown_is_rejected(self):
        self.client.get_object.return_value = {
            "Body": BytesIO(b"Different report"),
            "ETag": '"existing"',
        }
        with self.assertRaises(ValueError):
            self.preserve()
        self.client.put_object.assert_not_called()

    def test_access_denied_is_not_treated_as_missing(self):
        self.fail_read("AccessDenied", 403)
        with self.assertRaises(ClientError):
            self.preserve()
        self.client.put_object.assert_not_called()

    def test_candidate_manifest_is_captured_without_writing(self):
        manifest = {
            "schemaVersion": 1,
            "isSampleContent": False,
            "publication": {},
            "editions": [],
        }
        status = self.storage.replace_manifest(
            manifest=manifest,
            expected_etag='"existing"',
        )
        self.assertEqual(status, "would_update")
        self.assertEqual(self.storage.candidate_manifest, manifest)
        self.client.put_object.assert_not_called()


if __name__ == "__main__":
    unittest.main()