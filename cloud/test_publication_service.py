"""Test Lambda publication wiring without contacting AWS."""

import os
import unittest
from unittest.mock import Mock, patch

from cloud import publication_service as service
from cloud.lambda_function import lambda_handler


RUN_ID = "2026-12-03-001"
BUCKET = "test-publication-bucket"


class PublicationServiceTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(
            os.environ, {"MIP_S3_BUCKET": BUCKET}
        )
        environment.start()
        self.addCleanup(environment.stop)

        client_patch = patch.object(service.boto3, "client")
        self.client_factory = client_patch.start()
        self.addCleanup(client_patch.stop)

        self.client = self.client_factory.return_value
        self.client.meta.service_model.operation_model.return_value \
            .input_shape.members = {
                "IfMatch": object(),
                "IfNoneMatch": object(),
            }

    def test_both_publishers_receive_correct_storage_and_options(self):
        for action, status in (
            ("publish_briefing", "briefing_publication_completed"),
            ("publish_episode", "episode_publication_completed"),
        ):
            with self.subTest(action=action):
                publisher = Mock(return_value={
                    "run_id": RUN_ID,
                    "manifest_status": "unchanged",
                })
                with patch.object(service, action, publisher):
                    result = service.publish_run(
                        action=action, run_id=RUN_ID
                    )

                arguments = publisher.call_args.kwargs
                self.assertEqual(arguments["run_id"], RUN_ID)

                runs = arguments["run_storage"]
                publication = arguments["publication_storage"]
                self.assertEqual(runs.bucket, BUCKET)
                self.assertEqual(publication.bucket, BUCKET)
                self.assertIs(publication.client, self.client)

                self.assertFalse(hasattr(runs.client, "put_object"))
                runs.client.get_object(Bucket=BUCKET, Key="evidence")
                self.client.get_object.assert_called_with(
                    Bucket=BUCKET, Key="evidence"
                )

                if action == "publish_episode":
                    self.assertIs(arguments["publish"], True)

                self.assertEqual(result["status"], status)
                self.assertEqual(result["mode"], "publish")
                self.assertIs(result["generation_requested"], False)

                config = self.client_factory.call_args.kwargs["config"]
                self.assertEqual(
                    config.retries, {"total_max_attempts": 1}
                )
                self.assertEqual(config.connect_timeout, 5)
                self.assertEqual(config.read_timeout, 30)

    def test_invalid_input_fails_before_client_creation(self):
        for action, run_id in (
            ("submit_briefing", RUN_ID),
            ("publish_briefing", "../invalid"),
        ):
            with self.subTest(action=action, run_id=run_id):
                with self.assertRaises(ValueError):
                    service.publish_run(action=action, run_id=run_id)

        self.client_factory.assert_not_called()

    def test_missing_bucket_fails_before_client_creation(self):
        with patch.dict(os.environ, {"MIP_S3_BUCKET": ""}):
            with self.assertRaisesRegex(ValueError, "MIP_S3_BUCKET"):
                service.publish_run(
                    action="publish_briefing", run_id=RUN_ID
                )

        self.client_factory.assert_not_called()

    def test_unsupported_sdk_blocks_publication(self):
        self.client.meta.service_model.operation_model.return_value \
            .input_shape.members = {"IfNoneMatch": object()}

        with patch.object(service, "publish_briefing") as publisher:
            with self.assertRaisesRegex(RuntimeError, "conditional PUT"):
                service.publish_run(
                    action="publish_briefing", run_id=RUN_ID
                )

        publisher.assert_not_called()

    def test_publisher_failure_propagates_without_retry(self):
        for action in ("publish_briefing", "publish_episode"):
            with self.subTest(action=action):
                failure = RuntimeError("publication failed")
                with patch.object(
                    service, action, side_effect=failure
                ) as publisher:
                    with self.assertRaises(RuntimeError) as caught:
                        service.publish_run(
                            action=action, run_id=RUN_ID
                        )

                self.assertIs(caught.exception, failure)
                publisher.assert_called_once()

    def test_lambda_routes_both_publication_actions(self):
        for action in ("publish_briefing", "publish_episode"):
            with self.subTest(action=action):
                expected = {"status": "test_result"}
                with patch.object(
                    service, "publish_run", return_value=expected
                ) as operation:
                    result = lambda_handler(
                        {"action": action, "run_id": RUN_ID},
                        None,
                    )

                self.assertEqual(result, expected)
                operation.assert_called_once_with(
                    action=action, run_id=RUN_ID
                )


if __name__ == "__main__":
    unittest.main()