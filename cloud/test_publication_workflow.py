"""Offline publication routing and deadline checks."""

import copy
import unittest

from cloud.step_functions.build_workflow import build_definition
from cloud.test_text_workflow import route_choice


class PublicationWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.states = build_definition()["States"]
        self.data = {
            "run_context": {"run_id": "2026-12-03-001"},
            "workflow_budget": {
                "work_deadline": "2026-12-03T00:50:00Z",
                "cleanup_deadline": "2026-12-03T01:00:00Z",
            },
            "_test_context": {
                "State": {"EnteredTime": "2026-12-03T00:55:00Z"},
            },
        }

    def route(self, name):
        return route_choice(self.states, name, self.data)

    def result(self, label):
        return {
            "run_id": self.data["run_context"]["run_id"],
            "status": f"{label}_publication_completed",
            "mode": "publish",
            "generation_requested": False,
        }

    def test_briefing_errors_are_recorded_and_continue_to_script(self):
        task = self.states["PublishBriefing"]
        self.assertNotIn("Retry", task)
        catcher = task["Catch"][0]
        self.assertEqual(
            catcher["ResultPath"], "$.briefing_publication_error"
        )
        self.assertEqual(catcher["Next"], "BudgetBeforePrepareScript")

        self.data["briefing_publication"] = self.result("briefing")
        # Script work still requires time remaining before minute 50.
        self.data["_test_context"]["State"]["EnteredTime"] = (
            "2026-12-03T00:10:00Z"
        )
        self.assertEqual(self.route("CheckBriefingPublication"), "PrepareScript")

        self.data["briefing_publication"]["run_id"] = "wrong"
        self.assertEqual(
            self.route("CheckBriefingPublication"),
            "RecordBriefingPublicationFailure",
        )

    def test_episode_requires_successful_audio_and_release(self):
        self.data["audio_completion"] = {
            "status": "audio_completion_verified"
        }
        self.assertEqual(self.route("ChooseFinalAudioOutcome"), "PublishEpisode")

        self.data["audio_failure"] = {"Error": "EarlierFailure"}
        self.assertEqual(
            self.route("ChooseFinalAudioOutcome"), "AudioFailedAfterCleanup"
        )
        self.assertEqual(
            self.states["CheckAcknowledgedAudioRelease"]["Choices"][0]["Next"],
            "ChooseFinalAudioOutcome",
        )

    def test_episode_failure_ends_after_cleanup_without_retry(self):
        task = self.states["PublishEpisode"]
        self.assertNotIn("Retry", task)
        self.assertEqual(
            task["Catch"][0]["ResultPath"], "$.episode_publication_error"
        )
        self.assertEqual(
            task["Catch"][0]["Next"], "PublicationFailedAfterCleanup"
        )
        self.data["episode_publication"] = {"status": "unexpected"}
        self.assertEqual(
            self.route("CheckEpisodePublication"), "PublicationFailedAfterCleanup"
        )

    def test_final_success_requires_both_publications_and_no_errors(self):
        self.data["briefing_publication"] = self.result("briefing")
        self.data["episode_publication"] = self.result("episode")
        self.assertEqual(
            self.route("CheckFinalPublicationOutcome"), "AudioPipelineSucceeded"
        )

        baseline = copy.deepcopy(self.data)
        for label in ("briefing", "episode"):
            self.data = copy.deepcopy(baseline)
            self.data[f"{label}_publication_error"] = {"Error": "Failed"}
            self.assertEqual(
                self.route("CheckFinalPublicationOutcome"),
                "PublicationFailedAfterCleanup",
            )

            self.data = copy.deepcopy(baseline)
            self.data[f"{label}_publication"]["generation_requested"] = True
            self.assertEqual(
                self.route("CheckFinalPublicationOutcome"),
                "PublicationFailedAfterCleanup",
            )

    def test_publication_uses_existing_deadlines(self):
        self.assertEqual(
            self.route("BudgetBeforePublishBriefing"),
            "WorkflowWorkDeadlineExceeded",
        )
        self.assertEqual(
            self.route("BudgetBeforePublishEpisode"), "PublishEpisode"
        )
        self.data["_test_context"]["State"]["EnteredTime"] = (
            "2026-12-03T01:00:00Z"
        )
        self.assertEqual(
            self.route("BudgetBeforePublishEpisode"),
            "PublicationFailedAfterCleanup",
        )
        self.assertEqual(build_definition()["TimeoutSeconds"], 3600)


if __name__ == "__main__":
    unittest.main()