"""Offline tests for episode manifest merging."""

from copy import deepcopy
import unittest

from cloud.episode_publication import prepare_episode_manifest
from cloud.prepare_publication import empty_manifest


class EpisodePublicationTests(unittest.TestCase):
    def setUp(self):
        self.context = {
            "run_id": "2026-12-01-002",
            "episode_date": "2026-12-01",
            "as_of_timestamp": "2026-12-01T21:05:45-05:00",
            "timezone": "America/Toronto",
            "prompt_version": "v2",
        }
        self.attempt = "a" * 32
        key = (
            "runs/2026-12-01-002/audio/attempts/"
            f"{self.attempt}/render/episode.mp3"
        )
        self.completion = {
            "status": "audio_completion_verified",
            "run_id": self.context["run_id"],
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
        }
        self.base = empty_manifest()
        self.metadata = {"title": "Market update", "summary": "Markets rose."}

    def prepare(self, timestamp="2026-12-03T06:00:00-05:00"):
        return prepare_episode_manifest(
            self.base, self.context, self.completion,
            self.metadata, timestamp,
        )

    def test_audio_can_create_an_edition_before_briefing_publication(self):
        candidate, removed = self.prepare()
        edition = candidate["editions"][0]
        self.assertIsNone(edition["briefing"])
        self.assertEqual(removed, [])
        self.assertEqual(
            edition["episode"]["audioUrl"],
            "episodes/2026-12-01-002/"
            f"{self.attempt}/episode-2026-12-01-002.mp3",
        )
        self.assertEqual(edition["episode"]["audioDurationSeconds"], 812.32)
        self.assertFalse(edition["episode"]["isDemoAudio"])

    def test_preserves_briefing_topics_and_original_manifest(self):
        self.base["editions"].append({
            "editionId": "2026-12-01",
            "briefing": {"title": "Existing briefing", "publishedAt": "saved"},
            "topics": ["technology"],
            "episode": None,
        })
        original = deepcopy(self.base)
        candidate, _ = self.prepare()
        self.assertEqual(
            candidate["editions"][0]["briefing"],
            original["editions"][0]["briefing"],
        )
        self.assertEqual(candidate["editions"][0]["topics"], ["technology"])
        self.assertEqual(self.base, original)

    def test_repeat_preserves_all_timestamps(self):
        self.base, _ = self.prepare()
        original = deepcopy(self.base)
        candidate, _ = self.prepare("2026-12-03T07:00:00-05:00")
        self.assertEqual(candidate, original)

    def test_pending_or_wrong_run_is_rejected(self):
        for field, value in (
            ("status", "audio_completion_pending"),
            ("run_id", "2026-12-01-001"),
        ):
            with self.subTest(field=field):
                original = self.completion[field]
                self.completion[field] = value
                with self.assertRaises(ValueError):
                    self.prepare()
                self.completion[field] = original

    def test_another_attempt_cannot_replace_audio_for_same_run(self):
        self.base, _ = self.prepare()
        self.base["editions"][0]["episode"]["audioUrl"] = "different.mp3"
        with self.assertRaises(ValueError):
            self.prepare()

    def test_newer_episode_cannot_be_replaced(self):
        self.base, _ = self.prepare()
        self.base["editions"][0]["episode"]["episodeId"] = "2026-12-01-003"
        with self.assertRaises(ValueError):
            self.prepare()

    def test_invalid_mp3_and_duration_are_rejected(self):
        self.completion["artifacts"]["render/episode.mp3"]["bytes"] = 0
        with self.assertRaises(ValueError):
            self.prepare()
        self.completion["artifacts"]["render/episode.mp3"]["bytes"] = 123456
        self.completion["duration_seconds"] = float("nan")
        with self.assertRaises(ValueError):
            self.prepare()

    def test_retention_keeps_boundary_and_removes_expired_edition(self):
        for edition_id in ("2026-11-19", "2026-11-20"):
            self.base["editions"].append({
                "editionId": edition_id,
                "topics": [],
                "briefing": None,
                "episode": None,
            })
        candidate, removed = self.prepare()
        self.assertEqual(removed, ["2026-11-19"])
        self.assertEqual(
            [entry["editionId"] for entry in candidate["editions"]],
            ["2026-12-01", "2026-11-20"],
        )

    def test_expired_incoming_episode_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "14-day window"):
            self.prepare("2026-12-15T06:00:00-05:00")


if __name__ == "__main__":
    unittest.main()