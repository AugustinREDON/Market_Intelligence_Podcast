"""Offline retention policy checks."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from cloud.retention import preview


NOW = datetime(2027, 1, 20, 13, tzinfo=timezone.utc)


def item(key, modified="2026-12-21T12:00:00+00:00"):
    return {
        "Key": key,
        "Size": 100,
        "ETag": '"example"',
        "LastModified": datetime.fromisoformat(modified),
    }


class RetentionPreviewTests(unittest.TestCase):
    def setUp(self):
        self.baseline = {
            "schema_version": 1,
            "bucket": preview.BUCKET,
            "captured_at": "2026-12-04T03:25:00+00:00",
            "protected_keys": [
                "runs/2026-10-28-002/briefing.md",
            ],
            "protected_run_prefixes": [
                "runs/2026-10-28-002/",
            ],
        }
        self.items = [
            item("runs/2026-10-28-002/briefing.md"),
            item("runs/2026-10-28-002/later-added-file.json"),
            item("runs/2026-12-05-001/inputs.json"),
            item("runs/2026-12-18-001/briefing_acceptance.json"),
            item("runs/2026-12-18-001/audio_completion_result.json"),
            item("runs/2026-12-20-001/briefing_acceptance.json"),
            item(
                "published/content/briefings/"
                "briefing-2026-12-08-001.md"
            ),
        ]

    def run_preview(self, *, editions=None, verification_error=None):
        client = Mock()
        client.get_paginator.return_value.paginate.return_value = [
            {"Contents": self.items}
        ]
        client.get_object.return_value = {
            "Body": io.BytesIO(json.dumps({
                "editions": editions or [],
            }).encode())
        }

        session = Mock()
        session.client.return_value = client
        storage = Mock()
        storage.read_json.return_value = {
            "status": "audio_completion_verified"
        }
        clock = Mock(wraps=datetime)
        clock.now.return_value = NOW

        with tempfile.TemporaryDirectory() as folder:
            baseline_path = Path(folder) / "baseline.json"
            output_path = Path(folder) / "preview.json"
            baseline_path.write_text(json.dumps(self.baseline))

            with (
                patch.object(preview, "BASELINE", baseline_path),
                patch.object(preview, "OUTPUT", output_path),
                patch.object(preview, "datetime", clock),
                patch.object(
                    preview.boto3, "Session", return_value=session
                ),
                patch.object(
                    preview, "S3RunStorage", return_value=storage
                ),
                patch.object(
                    preview,
                    "load_accepted_briefing",
                    return_value={
                        "acceptance": {
                            "eligible_uses": ["continuity"]
                        }
                    },
                ),
                patch.object(
                    preview,
                    "load_verified_episode",
                    side_effect=verification_error,
                ),
                redirect_stdout(io.StringIO()),
            ):
                preview.main()

            report = json.loads(output_path.read_text())

        client.put_object.assert_not_called()
        client.delete_object.assert_not_called()
        client.delete_objects.assert_not_called()
        return report

    @staticmethod
    def candidates(report):
        return {entry["key"] for entry in report["candidate_objects"]}

    def test_existing_run_and_later_additions_are_protected(self):
        candidates = self.candidates(self.run_preview())
        self.assertFalse(any(
            key.startswith("runs/2026-10-28-002/")
            for key in candidates
        ))

    def test_old_nonmonthly_run_becomes_candidate(self):
        self.assertIn(
            "runs/2026-12-05-001/inputs.json",
            self.candidates(self.run_preview()),
        )

    def test_monthly_edition_and_latest_prior_state_are_kept(self):
        report = self.run_preview()
        self.assertEqual(
            report["monthly_selections"],
            {"2026-12": "2026-12-18-001"},
        )
        self.assertEqual(
            report["latest_accepted_prior_run"],
            "2026-12-20-001",
        )
        candidates = self.candidates(report)
        for run_id in ("2026-12-18-001", "2026-12-20-001"):
            self.assertFalse(any(
                key.startswith(f"runs/{run_id}/")
                for key in candidates
            ))

    def test_recent_upload_protects_entire_old_dated_run(self):
        self.items.append(item(
            "runs/2026-12-05-001/new-evidence.json",
            "2027-01-19T12:00:00+00:00",
        ))
        self.assertFalse(any(
            key.startswith("runs/2026-12-05-001/")
            for key in self.candidates(self.run_preview())
        ))

    def test_website_reference_protects_source_run(self):
        report = self.run_preview(editions=[{
            "briefing": {
                "markdownUrl": "briefings/briefing-2026-12-05-001.md"
            }
        }])
        self.assertNotIn(
            "runs/2026-12-05-001/inputs.json",
            self.candidates(report),
        )

    def test_published_file_without_source_folder_is_considered(self):
        self.assertIn(
            "published/content/briefings/briefing-2026-12-08-001.md",
            self.candidates(self.run_preview()),
        )

    def test_exact_baseline_key_remains_protected(self):
        key = "runs/2026-12-05-001/inputs.json"
        self.baseline["protected_keys"].append(key)
        self.assertNotIn(key, self.candidates(self.run_preview()))

    def test_invalid_monthly_evidence_stops_planning(self):
        with self.assertRaisesRegex(ValueError, "Invalid evidence"):
            self.run_preview(
                verification_error=ValueError("Invalid evidence")
            )


if __name__ == "__main__":
    unittest.main()