"""Offline tests of briefing publication order and repeat behavior."""

from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

from cloud.acceptance import text_sha256
from cloud.briefing_publication import publish_briefing
from cloud.prepare_publication import empty_manifest, prepare_manifest
from cloud.publication_storage import PublicationConflict


class BriefingPublicationTests(unittest.TestCase):
    def setUp(self):
        self.context = {
            "run_id": "2026-12-01-002",
            "episode_date": "2026-12-01",
            "as_of_timestamp": "2026-12-01T21:05:45-05:00",
            "timezone": "America/Toronto",
            "prompt_version": "v2",
        }
        self.markdown = (
            "# Market update\n\n"
            "## Executive Summary\n\n"
            "Markets rose as technology shares recovered.\n"
        )
        self.accepted = {
            "run_context": self.context,
            "briefing_markdown": self.markdown,
            "acceptance": {
                "briefing_sha256": text_sha256(self.markdown),
            },
        }
        self.loader = patch(
            "cloud.briefing_publication.load_accepted_briefing",
            return_value=self.accepted,
        )
        self.load = self.loader.start()
        self.addCleanup(self.loader.stop)

        self.base = empty_manifest()
        self.run_storage = Mock()
        self.publication = Mock()
        self.publication.read_manifest.return_value = (
            self.base, '"original-etag"'
        )
        self.publication.preserve_briefing.return_value = "created"
        self.publication.replace_manifest.return_value = "updated"

    def publish(self):
        return publish_briefing(
            run_id=self.context["run_id"],
            run_storage=self.run_storage,
            publication_storage=self.publication,
            published_at="2026-12-03T06:00:00-05:00",
        )

    def existing_report(self):
        manifest, _, _ = prepare_manifest(
            self.base,
            self.context,
            self.markdown,
            "2026-12-02T06:00:00-05:00",
        )
        self.base.clear()
        self.base.update(manifest)

    def test_verifies_acceptance_and_writes_markdown_before_manifest(self):
        result = self.publish()
        self.load.assert_called_once_with(
            run_id=self.context["run_id"],
            storage=self.run_storage,
        )
        calls = self.publication.mock_calls
        self.assertEqual(
            [call[0] for call in calls],
            ["read_manifest", "preserve_briefing", "replace_manifest"],
        )
        self.assertEqual(
            calls[1].kwargs["content"], self.markdown.encode("utf-8")
        )
        self.assertEqual(
            calls[2].kwargs["expected_etag"], '"original-etag"'
        )
        self.assertEqual(result["manifest_status"], "updated")
        self.assertFalse(result["generation_requested"])

    def test_acceptance_failure_prevents_all_publication_operations(self):
        self.load.side_effect = ValueError("Acceptance mismatch")
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.publication.mock_calls, [])

    def test_exact_text_mismatch_prevents_publication(self):
        self.accepted["briefing_markdown"] += "\n"
        with self.assertRaisesRegex(ValueError, "Exact Markdown"):
            self.publish()
        self.assertEqual(self.publication.mock_calls, [])

    def test_repeat_preserves_timestamps_audio_topics_and_metadata(self):
        self.existing_report()
        edition = self.base["editions"][0]
        edition["episode"] = {"status": "published", "title": "Audio"}
        edition["topics"] = ["technology"]
        edition["briefing"]["takeaways"] = ["Existing takeaway"]
        original = deepcopy(self.base)

        result = self.publish()

        self.assertEqual(self.base, original)
        self.assertEqual(result["manifest_status"], "unchanged")
        self.publication.preserve_briefing.assert_called_once()
        self.publication.replace_manifest.assert_not_called()

    def test_newer_report_preserves_audio_and_topics(self):
        self.existing_report()
        edition = self.base["editions"][0]
        edition["briefing"]["markdownUrl"] = (
            "briefings/briefing-2026-12-01-001.md"
        )
        edition["episode"] = {"status": "published", "title": "Audio"}
        edition["topics"] = ["technology"]
        original = deepcopy(self.base)

        self.publish()

        candidate = (
            self.publication.replace_manifest.call_args.kwargs["manifest"]
        )
        self.assertEqual(
            candidate["editions"][0]["episode"], edition["episode"]
        )
        self.assertEqual(
            candidate["editions"][0]["topics"], ["technology"]
        )
        self.assertEqual(self.base, original)

    def test_older_report_cannot_replace_newer_report(self):
        self.existing_report()
        self.base["editions"][0]["briefing"]["markdownUrl"] = (
            "briefings/briefing-2026-12-01-003.md"
        )
        with self.assertRaisesRegex(ValueError, "newer briefing"):
            self.publish()
        self.publication.preserve_briefing.assert_not_called()
        self.publication.replace_manifest.assert_not_called()

    def test_markdown_failure_prevents_manifest_write(self):
        self.publication.preserve_briefing.side_effect = ValueError(
            "Different stored bytes"
        )
        with self.assertRaises(ValueError):
            self.publish()
        self.publication.replace_manifest.assert_not_called()

    def test_manifest_conflict_propagates_without_retry(self):
        self.publication.replace_manifest.side_effect = PublicationConflict(
            "Manifest changed"
        )
        with self.assertRaises(PublicationConflict):
            self.publish()
        self.publication.replace_manifest.assert_called_once()

    def test_expired_editions_are_removed_from_manifest_only(self):
        self.base["editions"].append({
            "editionId": "2026-11-19",
            "topics": [],
            "briefing": None,
            "episode": None,
        })
        result = self.publish()
        self.assertEqual(
            result["removed_edition_ids"], ["2026-11-19"]
        )
        self.assertEqual(
            [call[0] for call in self.publication.mock_calls],
            ["read_manifest", "preserve_briefing", "replace_manifest"],
        )


if __name__ == "__main__":
    unittest.main()