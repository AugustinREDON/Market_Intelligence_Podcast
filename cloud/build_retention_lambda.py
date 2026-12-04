"""Build the retention Lambda ZIP without contacting AWS."""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from cloud.build_lambda import CODE_FILES


ROOT = Path(__file__).resolve().parent.parent
DEPENDENCIES = ROOT / "local_runs/lambda_build"
BUILD = ROOT / "local_runs/retention_lambda_build"
PACKAGE = ROOT / "local_runs/mip_retention_lambda.zip"

EXTRA_FILES = [
    "cloud/retention/preview.py",
    "cloud/retention/executor.py",
    "cloud/retention/cleanup_lock.py",
    "cloud/retention/protected-baseline.json",
]


def main():
    for required in (
        "boto3/__init__.py",
        "botocore/__init__.py",
        "openai/__init__.py",
    ):
        if not (DEPENDENCIES / required).is_file():
            raise FileNotFoundError(
                f"Missing existing Lambda dependency: {required}"
            )

    files = list(dict.fromkeys(CODE_FILES + EXTRA_FILES))
    for relative in files:
        source = ROOT / relative
        if not source.is_file():
            raise FileNotFoundError(source)
        if source.suffix == ".py":
            compile(source.read_text(encoding="utf-8"), relative, "exec")

    baseline = json.loads(
        (ROOT / EXTRA_FILES[-1]).read_text(encoding="utf-8")
    )
    if (
        baseline.get("schema_version") != 1
        or baseline.get("bucket")
        != "mip-storage-340015815972-us-east-2"
    ):
        raise ValueError("Unexpected protection baseline")

    if BUILD.exists():
        shutil.rmtree(BUILD)
    shutil.copytree(DEPENDENCIES, BUILD)

    # Refresh project code independently of the main Lambda build.
    shutil.rmtree(BUILD / "cloud", ignore_errors=True)

    for relative in files:
        destination = BUILD / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)

    for relative in ("cloud/__init__.py", "cloud/retention/__init__.py"):
        (BUILD / relative).write_text("", encoding="utf-8")

    # Inspect the bundled SDK, rather than the virtual environment's SDK.
    check = (
        "import sys; "
        f"sys.path.insert(0, {str(BUILD)!r}); "
        "import botocore; "
        "from botocore.session import get_session; "
        "members = get_session().get_service_model('s3')"
        ".operation_model('DeleteObject').input_shape.members; "
        "assert 'IfMatch' in members, "
        "'Bundled SDK lacks conditional deletion support'; "
        "print('Bundled botocore:', botocore.__version__)"
    )
    subprocess.run([sys.executable, "-c", check], check=True)

    with ZipFile(PACKAGE, "w", ZIP_DEFLATED) as archive:
        for path in sorted(BUILD.rglob("*")):
            if (
                path.is_file()
                and "__pycache__" not in path.parts
                and path.suffix != ".pyc"
            ):
                archive.write(path, path.relative_to(BUILD))

    with ZipFile(PACKAGE) as archive:
        if archive.testzip() is not None:
            raise ValueError("ZIP integrity check failed")
        names = set(archive.namelist())
        for required in files:
            if required not in names:
                raise ValueError(f"Missing packaged file: {required}")

    print(f"Created: {PACKAGE}")
    print(f"ZIP size: {PACKAGE.stat().st_size / 1024**2:.2f} MiB")
    print(
        "Protected baseline:",
        len(baseline["protected_keys"]),
        "keys and",
        len(baseline["protected_run_prefixes"]),
        "run folders",
    )
    print("Syntax, bundled SDK, and ZIP checks passed.")
    print("No AWS calls, deployment, or deletion performed.")


if __name__ == "__main__":
    main()