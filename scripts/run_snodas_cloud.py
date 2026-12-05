"""Download the SNODAS boundary asset and run the daily updater in Cloud Run."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from google.cloud import storage

ROOT = Path(__file__).resolve().parents[1]
BOUNDARY_PATH = Path("/tmp/snodas/cb_2025_us_state_500k.zip")


def boundary_object(uri: str) -> tuple[str, str]:
    if not uri.startswith("gs://"):
        raise ValueError("SNODAS_BOUNDARY_GCS_URI must use the gs://bucket/object format")
    bucket, separator, object_name = uri[5:].partition("/")
    if not bucket or not separator or not object_name:
        raise ValueError("SNODAS_BOUNDARY_GCS_URI must include both a bucket and an object")
    return bucket, object_name


def main() -> None:
    uri = os.environ.get("SNODAS_BOUNDARY_GCS_URI", "")
    bucket_name, object_name = boundary_object(uri)

    BOUNDARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    storage_client = storage.Client()
    storage_client.bucket(bucket_name).blob(object_name).download_to_filename(BOUNDARY_PATH)

    command = [
        sys.executable,
        str(ROOT / "scripts" / "update_snodas_daily.py"),
        "--project",
        os.environ.get("SNODAS_BQ_PROJECT", "snowmap-515822"),
        "--dataset",
        os.environ.get("SNODAS_BQ_DATASET", "snowmap"),
        "--table",
        os.environ.get("SNODAS_BQ_TABLE", "snodas_data_sandbox"),
        "--boundary-zip",
        str(BOUNDARY_PATH),
    ]
    subprocess.run(command, cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
