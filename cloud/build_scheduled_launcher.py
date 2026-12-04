"""Package the scheduled launcher and generate its IAM documents."""

import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "local_runs" / "scheduled_launcher"

FILES = [
    "cloud/scheduled_launcher.py",
    "cloud/acceptance.py",
    "cloud/output_validation.py",
    "cloud/run_context.py",
    "cloud/storage.py",
]

ACCOUNT = "340015815972"
REGION = "us-east-2"
BUCKET = "mip-storage-340015815972-us-east-2"
FUNCTION_NAME = "mip-scheduled-launcher"


def main():
    # Check every source file before building.
    for relative in FILES:
        source = ROOT / relative
        compile(source.read_text(encoding="utf-8"), relative, "exec")

    OUTPUT.mkdir(parents=True, exist_ok=True)
    package_path = OUTPUT / "launcher.zip"

    with ZipFile(package_path, "w", ZIP_DEFLATED) as package:
        package.writestr("cloud/__init__.py", "")
        for relative in FILES:
            package.write(ROOT / relative, relative)

    with ZipFile(package_path) as package:
        if package.testzip() is not None:
            raise ValueError("ZIP integrity check failed")

    trust = {
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"Service": "lambda.amazonaws.com"},
            "Action": "sts:AssumeRole",
        }],
    }

    artifacts = [
        "inputs.json",
        "briefing_response_id.json",
        "briefing_validation.json",
        "briefing.md",
        "carry_forward.json",
        "briefing_sources.json",
        "briefing_acceptance.json",
    ]

    permissions = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "ListRunArtifacts",
                "Effect": "Allow",
                "Action": "s3:ListBucket",
                "Resource": f"arn:aws:s3:::{BUCKET}",
                "Condition": {
                    "StringLike": {"s3:prefix": "runs/*"}
                },
            },
            {
                "Sid": "ReadPriorBriefingArtifacts",
                "Effect": "Allow",
                "Action": "s3:GetObject",
                "Resource": [
                    f"arn:aws:s3:::{BUCKET}/runs/*/{name}"
                    for name in artifacts
                ],
            },
            {
                "Sid": "StartMIPPipeline",
                "Effect": "Allow",
                "Action": "states:StartExecution",
                "Resource": (
                    f"arn:aws:states:{REGION}:{ACCOUNT}:"
                    "stateMachine:mip-text-pipeline"
                ),
            },
            {
                "Sid": "CreateLogGroup",
                "Effect": "Allow",
                "Action": "logs:CreateLogGroup",
                "Resource": f"arn:aws:logs:{REGION}:{ACCOUNT}:*",
            },
            {
                "Sid": "WriteLauncherLogs",
                "Effect": "Allow",
                "Action": [
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                ],
                "Resource": (
                    f"arn:aws:logs:{REGION}:{ACCOUNT}:"
                    f"log-group:/aws/lambda/{FUNCTION_NAME}:*"
                ),
            },
        ],
    }

    for name, document in (
        ("trust.json", trust),
        ("permissions.json", permissions),
    ):
        (OUTPUT / name).write_text(
            json.dumps(document, indent=2) + "\n",
            encoding="utf-8",
        )

    print(f"Package: {package_path}")
    print(f"Included {len(FILES)} source files plus package initializer.")
    print("Syntax and ZIP integrity checks passed.")
    print("IAM documents generated. No AWS calls performed.")


if __name__ == "__main__":
    main()