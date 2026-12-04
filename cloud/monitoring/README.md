# Pipeline alerts and recovery

## Scope

The alerts.yaml CloudFormation template monitors the existing
mip-text-pipeline Standard workflow.

It sends FAILED, TIMED_OUT, and ABORTED execution notifications through
the mip-pipeline-alerts SNS topic.

Recipients are separate SNS email subscriptions. Email addresses are
not stored in this repository.

This stack does not start executions or retry generation. EventBridge
and SNS may retry notification delivery.

Notifications are best effort and may arrive late or more than once.
They are not proof that the EC2 worker stopped.

This rule does not detect a run that never started. Missing-run
monitoring must be considered when scheduling is enabled.

## Changing the notification address

1. Subscribe the new email address to the existing alert topic.
2. Confirm the subscription from the new address's inbox.
3. Send a clearly labelled test notification to the topic.
4. Verify that the new address receives it.
5. Remove only the old email subscription.

Keep the old subscription until delivery to the new address is verified.
Multiple confirmed recipients can remain subscribed if desired.

## First response to an alert

Use the execution ARN from the notification.

From the repository root:

```bash
MIP_EXECUTION_ARN='PASTE_EXECUTION_ARN_FROM_ALERT'

aws stepfunctions describe-execution \
  --execution-arn "$MIP_EXECUTION_ARN" \
  --region us-east-2 \
  --profile mip_generate_text \
  --query '{Status:status,Started:startDate,Stopped:stopDate,Error:error,Cause:cause}' \
  --output json \
  --no-cli-pager

aws ec2 describe-instances \
  --instance-ids i-0acf87a780fb97103 \
  --region us-east-2 \
  --profile mip_generate_text \
  --query 'Reservations[].Instances[].State.Name' \
  --output json \
  --no-cli-pager
```

Inspect the execution history in Step Functions for the original failed
task and its input/output. A final cleanup or publication error can
follow an earlier failure.

If the worker is running or stopping, reconcile the execution,
ownership, startup, and outstanding SSM command evidence before taking
action. Do not blindly stop a worker that may belong to another run.

A stopped instance alone is not permission to delete ownership records.

## Publication recovery

PublicationFailedAfterCleanup means the workflow reached its
publication failure path after audio completion, shutdown, and
ownership release.

Other errors, including an overall timeout or manual abort, do not
establish those cleanup guarantees. Inspect their evidence first.

Use the original run ID from the execution input. Do not create a new
run ID to recover publication.

From the repository root:

```bash
MIP_RUN_ID='PASTE_ORIGINAL_RUN_ID'

aws s3api head-object \
  --bucket mip-storage-340015815972-us-east-2 \
  --key published/content/manifest.json \
  --region us-east-2 \
  --profile mip_generate_text \
  --query '{ETag:ETag,LastModified:LastModified,ContentLength:ContentLength}' \
  --output json \
  --no-cli-pager

python -m cloud.publish_briefing \
  --run-id "$MIP_RUN_ID" \
  --bucket mip-storage-340015815972-us-east-2 \
  --region us-east-2 \
  --profile mip_generate_text

python -m cloud.publish_episode \
  --run-id "$MIP_RUN_ID" \
  --bucket mip-storage-340015815972-us-east-2 \
  --region us-east-2 \
  --profile mip_generate_text
```

These publisher commands default to read-only previews and revalidate
the saved evidence.

Review proposed asset creation, manifest changes, and removed edition
IDs before adding --publish to the relevant command.

An identical repeat should report unchanged asset and manifest
statuses, with generation_requested false.

After publication, check the manifest again and inspect the website.
If both publishers reported unchanged, the manifest ETag and
LastModified should match the baseline, provided no concurrent
publication occurred.

Publication recovery does not change the original failed execution
status to SUCCEEDED. Record the recovery result separately.

## When verification fails

Stop and inspect the specific error. Do not modify accepted reports,
bypass hashes or retention, remove ownership records, or restart the
full pipeline as a publication recovery action.

An older edition may be outside the current 14-day publication window.
Do not change its date to bypass that policy.

Recovery of incomplete research, script generation, or audio generation
requires separate review. Do not automatically redrive an execution:
it can repeat generation or worker operations.
