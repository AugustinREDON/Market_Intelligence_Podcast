"""Offline checks for episode publication order and failure handling."""

from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

from cloud.prepare_publication import empty_manifest
from cloud.publication_storage import PublicationConflict
from cloud.publish_episode import publish_episode


class EpisodePublisherTests(unittest.TestCase):
    def setUp(self):
        self.run_id = "2026-12-01-002"
        self.attempt = "a" * 32
        self.context = {
            "run_id": self.run_id,
            "episode_date": "2026-12-01",
            "as_of_timestamp": "2026-12-01T21:05:45-05:00",
            "timezone": "America/Toronto",
            "prompt_version": "v2",
        }
        key = (
            f"runs/{self.run_id}/audio/attempts/"
            f"{self.attempt}/render/episode.mp3"
        )
        self.verified = {
            "run_context": self.context,
            "briefing_markdown": (
                "# Market update\n\n"
                "## Executive Summary\n\n"
                "Markets rose as technology shares recovered.\n"
            ),
            "completion": {
                "status": "audio_completion_verified",
                "run_id": self.run_id,
                "attempt_id": self.attempt,
                "duration_seconds": 812.32,
                "mp3_key": key,
                "artifacts": {
                    "render/episode.mp3": {
                        "key": key,
                        "sha256": "b" * 64,
                        "bytes": 123456,
                    },
                },
            },
        }
        loader = patch(
            "cloud.publish_episode.load_verified_episode",
            return_value=self.verified,
        )
        self.load = loader.start()
        self.addCleanup(loader.stop)

        self.runs = Mock()
        self.publication = Mock()
        self.base = empty_manifest()
        self.publication.read_manifest.return_value = (
            self.base, '"original-etag"'
        )
        self.publication.preserve_episode.return_value = "created"
        self.publication.replace_manifest.return_value = "updated"

    def run_publication(self, *, publish=False, published_at=None):
        return publish_episode(
            run_id=self.run_id,
            run_storage=self.runs,
            publication_storage=self.publication,
            publish=publish,
            published_at=published_at or "2026-12-03T06:00:00-05:00",
        )

    def test_preview_never_updates_manifest(self):
        self.publication.preserve_episode.return_value = "would_create"
        result = self.run_publication()
        self.assertEqual(result["mode"], "preview")
        self.assertEqual(result["manifest_status"], "would_update")
        self.assertIn("candidate_manifest", result)
        self.assertTrue(
            self.publication.preserve_episode.call_args.kwargs["preview"]
        )
        self.publication.replace_manifest.assert_not_called()

    def test_live_publication_transfers_audio_before_manifest(self):
        self.run_publication(publish=True)
        self.load.assert_called_once_with(
            run_id=self.run_id, storage=self.runs
        )
        self.assertEqual(
            [call[0] for call in self.publication.mock_calls],
            ["read_manifest", "preserve_episode", "replace_manifest"],
        )
        self.assertFalse(
            self.publication.preserve_episode.call_args.kwargs["preview"]
        )
        self.assertEqual(
            self.publication.replace_manifest.call_args.kwargs[
                "expected_etag"
            ],
            '"original-etag"',
        )

    def test_verification_failure_prevents_publication_operations(self):
        self.load.side_effect = ValueError("Evidence mismatch")
        with self.assertRaises(ValueError):
            self.run_publication(publish=True)
        self.assertEqual(self.publication.mock_calls, [])

    def test_transfer_failure_prevents_manifest_write(self):
        self.publication.preserve_episode.side_effect = ValueError(
            "MP3 hash differs"
        )
        with self.assertRaises(ValueError):
            self.run_publication(publish=True)
        self.publication.replace_manifest.assert_not_called()

    def test_conflict_stops_without_retry(self):
        self.publication.replace_manifest.side_effect = PublicationConflict(
            "Manifest changed"
        )
        with self.assertRaises(PublicationConflict):
            self.run_publication(publish=True)
        self.publication.replace_manifest.assert_called_once()

    def test_repeat_preserves_manifest_and_timestamps(self):
        preview = self.run_publication()
        self.base = deepcopy(preview["candidate_manifest"])
        original = deepcopy(self.base)
        self.publication.read_manifest.return_value = (
            self.base, '"new-etag"'
        )
        self.publication.reset_mock()
        self.publication.preserve_episode.return_value = "unchanged"

        result = self.run_publication(
            publish=True,
            published_at="2026-12-03T07:00:00-05:00",
        )
        self.assertEqual(result["manifest_status"], "unchanged")
        self.assertEqual(self.base, original)
        self.publication.replace_manifest.assert_not_called()

    def test_expired_episode_cannot_transfer_or_update_manifest(self):
        with self.assertRaisesRegex(ValueError, "14-day window"):
            self.run_publication(
                publish=True,
                published_at="2026-12-15T06:00:00-05:00",
            )
        self.publication.preserve_episode.assert_not_called()
        self.publication.replace_manifest.assert_not_called()


if __name__ == "__main__":
    unittest.main()