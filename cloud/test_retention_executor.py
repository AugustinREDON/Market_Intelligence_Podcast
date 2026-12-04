"""Offline checks for retention deletion boundaries and concurrent changes."""

import io
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError

from cloud.retention import executor, preview
from cloud.test_retention_preview import NOW, item


class RetentionExecutorTests(unittest.TestCase):
    def setUp(self):
        self.baseline = {
            "schema_version": 1, "bucket": preview.BUCKET,
            "captured_at": "2026-12-04T03:25:00+00:00",
            "protected_keys": [], "protected_run_prefixes": [],
        }
        self.key = "runs/2026-12-05-001/inputs.json"
        self.objects = [item(self.key)]
        self.entry = preview.object_record(self.objects[0])
        self.plan = {
            "manifest_etag": '"manifest"',
            "monthly_selections": {"2026-12": "2026-12-18-001"},
            "latest_accepted_prior_run": "2026-12-20-001",
            "new_run_decisions": [{
                "run_id": "2026-12-05-001", "keep_reasons": [],
            }],
            "candidate_objects": [self.entry],
            "run_snapshots": {"2026-12-05-001": [dict(self.entry)]},
        }
        self.client = Mock()
        self.client.meta.service_model.operation_model.return_value.input_shape.members = {
            "IfMatch": None,
        }
        self.client.get_bucket_versioning.return_value = {}
        self.client.get_paginator.return_value.paginate.side_effect = self.paginate
        self.client.head_object.side_effect = self.head
        self.workflow = Mock()
        self.workflow.list_executions.return_value = {"executions": []}

    def paginate(self, **kwargs):
        return [{"Contents": [
            obj for obj in self.objects
            if obj["Key"].startswith(kwargs["Prefix"])
        ]}]

    def head(self, **kwargs):
        if kwargs["Key"] == executor.MANIFEST_KEY:
            return {"ETag": '"manifest"'}
        obj = next(obj for obj in self.objects if obj["Key"] == kwargs["Key"])
        return {
            "ETag": obj["ETag"], "ContentLength": obj["Size"],
            "LastModified": obj["LastModified"],
        }

    def cleanup(self, **kwargs):
        options = {
            "client": self.client, "workflow_client": self.workflow,
            "baseline": self.baseline, "now": NOW,
        }
        options.update(kwargs)
        with (
            patch.object(preview, "build_plan", return_value=self.plan),
            redirect_stdout(io.StringIO()),
        ):
            return executor.run_cleanup(**options)

    def test_default_is_preview(self):
        result = self.cleanup()
        self.assertEqual(result["status"], "preview")
        self.client.delete_object.assert_not_called()
        self.workflow.list_executions.assert_not_called()

    def test_eligible_object_uses_exact_etag(self):
        result = self.cleanup(apply=True)
        self.assertEqual(result["deleted_count"], 1)
        self.client.delete_object.assert_called_once_with(
            Bucket=preview.BUCKET, Key=self.key, IfMatch='"example"',
        )

    def test_active_pipeline_skips_cleanup(self):
        self.workflow.list_executions.return_value = {"executions": [{}]}
        result = self.cleanup(apply=True)
        self.assertEqual(result["status"], "skipped_active_pipeline")
        self.client.delete_object.assert_not_called()

    def test_pipeline_starting_after_planning_stops_cleanup(self):
        self.workflow.list_executions.side_effect = [
            {"executions": []}, {"executions": [{}]},
        ]
        result = self.cleanup(apply=True)
        self.assertEqual(result["status"], "stopped_active_pipeline")
        self.client.delete_object.assert_not_called()

    def test_protected_baseline_key_cannot_be_deleted(self):
        self.baseline["protected_keys"].append(self.key)
        with self.assertRaises(executor.RetentionConflict):
            self.cleanup(apply=True)
        self.client.delete_object.assert_not_called()

    def test_protected_run_folder_cannot_be_deleted(self):
        self.baseline["protected_run_prefixes"].append("runs/2026-12-05-001/")
        with self.assertRaises(executor.RetentionConflict):
            self.cleanup(apply=True)
        self.client.delete_object.assert_not_called()

    def test_monthly_and_continuity_runs_cannot_be_deleted(self):
        for field, value in (
            ("monthly_selections", {"2026-12": "2026-12-05-001"}),
            ("latest_accepted_prior_run", "2026-12-05-001"),
        ):
            with self.subTest(field=field):
                original = self.plan[field]
                self.plan[field] = value
                with self.assertRaises(executor.RetentionConflict):
                    self.cleanup(apply=True)
                self.plan[field] = original
        self.client.delete_object.assert_not_called()

    def test_unrecognized_key_cannot_be_deleted(self):
        self.entry["key"] = "assets/model.zip"
        with self.assertRaises(executor.RetentionConflict):
            self.cleanup(apply=True)
        self.client.delete_object.assert_not_called()

    def test_recent_or_prebaseline_object_cannot_be_deleted(self):
        for modified in (
            "2027-01-19T12:00:00+00:00", "2026-12-03T12:00:00+00:00",
        ):
            with self.subTest(modified=modified):
                self.entry["last_modified"] = modified
                with self.assertRaises(executor.RetentionConflict):
                    self.cleanup(apply=True)
        self.client.delete_object.assert_not_called()

    def test_new_run_object_stops_cleanup(self):
        self.objects.append(item("runs/2026-12-05-001/new-evidence.json"))
        with self.assertRaisesRegex(executor.RetentionConflict, "inventory changed"):
            self.cleanup(apply=True)
        self.client.delete_object.assert_not_called()

    def test_manifest_change_stops_cleanup(self):
        self.client.head_object.side_effect = lambda **kwargs: {"ETag": '"changed"'}
        with self.assertRaisesRegex(executor.RetentionConflict, "manifest changed"):
            self.cleanup(apply=True)
        self.client.delete_object.assert_not_called()

    def test_object_rewrite_with_same_etag_stops_cleanup(self):
        def changed_head(**kwargs):
            result = self.head(**kwargs)
            if kwargs["Key"] == self.key:
                result["LastModified"] = datetime.fromisoformat(
                    "2027-01-19T12:00:00+00:00"
                )
            return result
        self.client.head_object.side_effect = changed_head
        with self.assertRaisesRegex(executor.RetentionConflict, "Object changed"):
            self.cleanup(apply=True)
        self.client.delete_object.assert_not_called()

    def test_conditional_failure_is_not_retried(self):
        self.client.delete_object.side_effect = ClientError({
            "Error": {"Code": "PreconditionFailed", "Message": "Changed"},
            "ResponseMetadata": {"HTTPStatusCode": 412},
        }, "DeleteObject")
        with self.assertRaises(ClientError):
            self.cleanup(apply=True)
        self.assertEqual(self.client.delete_object.call_count, 1)

    def test_low_time_budget_stops_without_deleting(self):
        result = self.cleanup(apply=True, remaining_time=lambda: 1_000)
        self.assertEqual(result["status"], "stopped_time_budget")
        self.client.delete_object.assert_not_called()

    def test_changed_versioning_stops_cleanup(self):
        self.client.get_bucket_versioning.return_value = {"Status": "Enabled"}
        with self.assertRaisesRegex(RuntimeError, "versioning changed"):
            self.cleanup(apply=True)
        self.client.delete_object.assert_not_called()

    def test_missing_conditional_sdk_support_stops_cleanup(self):
        self.client.meta.service_model.operation_model.return_value.input_shape.members = {}
        with self.assertRaisesRegex(RuntimeError, "conditional deletion"):
            self.cleanup(apply=True)
        self.client.delete_object.assert_not_called()

    def test_missing_deletion_authorization_rejected_before_aws(self):
        with patch.object(executor.boto3, "client") as client:
            with self.assertRaisesRegex(ValueError, "confirm_deletion"):
                executor.lambda_handler({"dry_run": False}, None)
            client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
