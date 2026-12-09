"""Load recent SNODAS dates that are missing from BigQuery."""

from __future__ import annotations

import argparse
from datetime import date, timedelta
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BOUNDARY = ROOT / "data" / "raw" / "cb_2025_us_state_500k.zip"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="snowmap-515822")
    parser.add_argument("--dataset", default="snowmap")
    parser.add_argument(
        "--table", default="snodas_data_sandbox",
        help="Destination table (default: snodas_data_sandbox)",
    )
    parser.add_argument(
        "--end", type=date.fromisoformat, default=date.today() - timedelta(days=1),
        help="Inclusive end date; defaults to yesterday",
    )
    parser.add_argument(
        "--lookback-days", type=int, default=2,
        help="Include this many dates before --end so late archives are retried (default: 2)",
    )
    parser.add_argument("--boundary-zip", type=Path, default=DEFAULT_BOUNDARY)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--keep-archives", action="store_true")
    parser.add_argument("--keep-csv", action="store_true")
    parser.add_argument("--raster-bucket", default=os.getenv("SNODAS_RASTER_BUCKET"),
                        help="Upload generated .snvr files to this Cloud Storage bucket")
    args = parser.parse_args()

    if args.lookback_days < 0:
        parser.error("--lookback-days must be zero or greater")
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    if not args.boundary_zip.is_file():
        parser.error(f"Boundary ZIP does not exist: {args.boundary_zip}")

    start = args.end - timedelta(days=args.lookback_days)
    print(
        f"Updating SNODAS observations from {start} through {args.end} "
        f"in {args.project}.{args.dataset}.{args.table}",
        flush=True,
    )

    command = [
        sys.executable, str(ROOT / "scripts" / "backfill_snodas.py"),
        "--start", start.isoformat(), "--end", args.end.isoformat(),
        "--project", args.project, "--dataset", args.dataset,
        "--table", args.table,
        "--append",
        "--ingestion-time-partitioned",
        "--boundary-zip", str(args.boundary_zip),
        "--workers", str(args.workers),
    ]
    if args.keep_archives:
        command.append("--keep-archives")
    if args.keep_csv:
        command.append("--keep-csv")
    if args.raster_bucket:
        command.extend(["--raster-bucket", args.raster_bucket])

    result = subprocess.run(command, cwd=ROOT, check=False)
    if result.returncode:
        raise SystemExit(f"SNODAS daily update failed with exit code {result.returncode}")

    # Keep the scheduled Cloud Run job as the single daily entry point for both
    # snow datasets. SNOTEL maintains its own BigQuery-based overlap window.
    snotel_command = [
        sys.executable, str(ROOT / "scripts" / "update_snotel_daily.py"),
        "--project", args.project, "--dataset", args.dataset,
    ]
    print("Starting daily SNOTEL update", flush=True)
    snotel_result = subprocess.run(snotel_command, cwd=ROOT, check=False)
    if snotel_result.returncode:
        raise SystemExit(f"SNOTEL daily update failed with exit code {snotel_result.returncode}")


if __name__ == "__main__":
    main()
