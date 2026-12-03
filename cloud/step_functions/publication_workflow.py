"""Add publication states without contacting AWS."""


def add_publication_states(states, *, lambda_arn):
    def completed(path, status):
        return [
            {"Variable": f"{path}.status", "StringEquals": status},
            {
                "Variable": f"{path}.run_id",
                "StringEqualsPath": "$.run_context.run_id",
            },
            {"Variable": f"{path}.mode", "StringEquals": "publish"},
            {
                "Variable": f"{path}.generation_requested",
                "BooleanEquals": False,
            },
        ]

    for label, action, status, next_state, failure_state in (
        (
            "Briefing",
            "publish_briefing",
            "briefing_publication_completed",
            "PrepareScript",
            "RecordBriefingPublicationFailure",
        ),
        (
            "Episode",
            "publish_episode",
            "episode_publication_completed",
            "CheckFinalPublicationOutcome",
            "PublicationFailedAfterCleanup",
        ),
    ):
        path = f"$.{label.lower()}_publication"
        error_path = f"{path}_error"

        states[f"Publish{label}"] = {
            "Type": "Task",
            "Resource": lambda_arn,
            "Parameters": {
                "action": action,
                "run_id.$": "$.run_context.run_id",
            },
            "ResultPath": path,
            "TimeoutSeconds": 125,
            "Catch": [{
                "ErrorEquals": ["States.ALL"],
                "ResultPath": error_path,
                "Next": next_state if label == "Briefing" else failure_state,
            }],
            "Next": f"Check{label}Publication",
        }

        states[f"Check{label}Publication"] = {
            "Type": "Choice",
            "Choices": [{
                "And": completed(path, status),
                "Next": next_state,
            }],
            "Default": failure_state,
        }

    states["RecordBriefingPublicationFailure"] = {
        "Type": "Pass",
        "Result": {"Error": "UnexpectedBriefingPublicationResult"},
        "ResultPath": "$.briefing_publication_error",
        "Next": "PrepareScript",
    }

    states["CheckFinalPublicationOutcome"] = {
        "Type": "Choice",
        "Choices": [{
            "And": [
                {
                    "Variable": "$.briefing_publication_error",
                    "IsPresent": False,
                },
                {
                    "Variable": "$.episode_publication_error",
                    "IsPresent": False,
                },
                *completed(
                    "$.briefing_publication",
                    "briefing_publication_completed",
                ),
                *completed(
                    "$.episode_publication",
                    "episode_publication_completed",
                ),
            ],
            "Next": "AudioPipelineSucceeded",
        }],
        "Default": "PublicationFailedAfterCleanup",
    }

    states["PublicationFailedAfterCleanup"] = {
        "Type": "Fail",
        "Error": "PublicationFailedAfterCleanup",
        "Cause": (
            "Audio completed, worker stopped, and ownership released. "
            "Publication failed, returned an unexpected result, or ran "
            "out of time. Recover publication from accepted outputs; "
            "do not regenerate."
        ),
    }

    states["CheckBriefingAcceptance"]["Choices"][0]["Next"] = "PublishBriefing"
    states["ChooseFinalAudioOutcome"]["Choices"][0]["Next"] = "PublishEpisode"