"""Offline checks for verified MP3 transfer."""

import hashlib
from io import BytesIO
import unittest
from unittest.mock import Mock

from botocore.exceptions import ClientError

from cloud.episode_storage import S3EpisodeStorage


def s3_error(code, status):
    return ClientError(
        {
            "Error": {"Code": code},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        "TestOperation",
    )


class EpisodeStorageTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.storage = S3EpisodeStorage(
            bucket="test-bucket", client=self.client
        )
        self.run_id = "2026-12-01-002"
        self.attempt = "a" * 32
        self.content = b"Exact MP3 bytes for an offline storage test"
        self.artifact = {
            "key": (
                f"runs/{self.run_id}/audio/attempts/"
                f"{self.attempt}/render/episode.mp3"
            ),
            "bytes": len(self.content),
            "sha256": hashlib.sha256(self.content).hexdigest(),
        }

    def response(self, content=None):
        content = self.content if content is None else content
        return {
            "Body": BytesIO(content),
            "ContentLength": len(content),
        }

    def transfer(self, **kwargs):
        return self.storage.preserve_episode(
            run_id=self.run_id,
            attempt_id=self.attempt,
            artifact=self.artifact,
            **kwargs,
        )

    def absent_then_source(self, content=None):
        self.client.get_object.side_effect = [
            s3_error("NoSuchKey", 404),
            self.response(content),
        ]

    def test_default_preview_verifies_source_without_uploading(self):
        self.absent_then_source()
        self.assertEqual(self.transfer(), "would_create")
        self.client.put_object.assert_not_called()

    def test_upload_preserves_exact_bytes_and_attempt_path(self):
        self.absent_then_source()
        uploaded = {}

        def capture(**kwargs):
            uploaded.update(kwargs)
            uploaded["content"] = kwargs["Body"].read()
            return {}

        self.client.put_object.side_effect = capture
        self.assertEqual(self.transfer(preview=False), "created")
        self.assertEqual(uploaded["content"], self.content)
        self.assertEqual(uploaded["IfNoneMatch"], "*")
        self.assertEqual(uploaded["ContentType"], "audio/mpeg")
        self.assertEqual(
            uploaded["Key"],
            f"published/content/episodes/{self.run_id}/{self.attempt}/"
            f"episode-{self.run_id}.mp3",
        )

    def test_identical_destination_needs_no_upload(self):
        self.client.get_object.return_value = self.response()
        self.assertEqual(self.transfer(preview=False), "unchanged")
        self.client.get_object.assert_called_once()
        self.client.put_object.assert_not_called()

    def test_different_destination_is_never_overwritten(self):
        changed = bytes([self.content[0] ^ 1]) + self.content[1:]
        self.client.get_object.return_value = self.response(changed)
        with self.assertRaisesRegex(ValueError, "Audio bytes differ"):
            self.transfer(preview=False)
        self.client.put_object.assert_not_called()

    def test_wrong_source_hash_blocks_upload(self):
        changed = bytes([self.content[0] ^ 1]) + self.content[1:]
        self.absent_then_source(changed)
        with self.assertRaisesRegex(ValueError, "Audio bytes differ"):
            self.transfer(preview=False)
        self.client.put_object.assert_not_called()

    def test_wrong_source_size_blocks_upload(self):
        self.absent_then_source(b"Short")
        with self.assertRaisesRegex(ValueError, "size differs"):
            self.transfer(preview=False)
        self.client.put_object.assert_not_called()

    def test_concurrent_identical_creation_is_unchanged(self):
        self.client.get_object.side_effect = [
            s3_error("NoSuchKey", 404),
            self.response(),
            self.response(),
        ]
        self.client.put_object.side_effect = s3_error(
            "PreconditionFailed", 412
        )
        self.assertEqual(self.transfer(preview=False), "unchanged")
        self.client.put_object.assert_called_once()

    def test_access_denied_is_not_missing(self):
        self.client.get_object.side_effect = s3_error("AccessDenied", 403)
        with self.assertRaises(ClientError):
            self.transfer(preview=False)
        self.client.put_object.assert_not_called()

    def test_artifact_from_another_attempt_is_rejected(self):
        self.artifact["key"] = "runs/another-attempt/episode.mp3"
        with self.assertRaises(ValueError):
            self.transfer()
        self.client.get_object.assert_not_called()
        self.client.put_object.assert_not_called()


if __name__ == "__main__":
    unittest.main()