"""Fetch and load Utah SNOTEL observations for the SNODAS backfill period."""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_START = date(2025, 10, 1)
DEFAULT_END = date(2026, 6, 30)
DEFAULT_OUTPUT = ROOT / "data" / "processed" / "snotel_daily_awdb.csv"
DEFAULT_METADATA = ROOT / "data" / "processed" / "snotel_stations_awdb.json"


def run_command(command: list[str]) -> str:
    result = subprocess.run(
        command,
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        raise RuntimeError(f"Pipeline command failed with exit code {result.returncode}")
    return result.stdout


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, default=DEFAULT_START,
                        help="Inclusive start date (YYYY-MM-DD; default: 2025-10-01)")
    parser.add_argument("--end", type=date.fromisoformat, default=DEFAULT_END,
                        help="Inclusive end date (YYYY-MM-DD; default: 2026-06-30)")
    parser.add_argument("--project", default="snowmap-515822",
                        help="BigQuery project ID; authentication uses Application Default Credentials")
    parser.add_argument("--dataset", default="snowmap", help="Existing BigQuery dataset ID")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT,
                        help="Path for the fetched observations CSV")
    parser.add_argument("--metadata-output", type=Path, default=DEFAULT_METADATA,
                        help="Path for the Utah station metadata snapshot")
    parser.add_argument("--elements", default="WTEQ,SNWD",
                        help="Comma-separated AWDB element codes (default: WTEQ,SNWD)")
    parser.add_argument("--refresh-stations", action="store_true",
                        help="Replace the BigQuery station metadata table")
    parser.add_argument("--station-table", default="snotel_station")
    parser.add_argument("--daily-table", default="snotel_daily")
    args = parser.parse_args()

    if args.end < args.start:
        parser.error("--end must be on or after --start")

    fetch_command = [
        sys.executable, str(ROOT / "scripts" / "fetch_awdb_snotel.py"),
        "--start", args.start.isoformat(), "--end", args.end.isoformat(),
        "--output", str(args.output), "--metadata-output", str(args.metadata_output),
        "--elements", args.elements,
    ]
    # Include stations that may have become inactive since the backfill period;
    # the fetcher retains only stations with observations in the requested dates.
    fetch_command.append("--include-inactive")

    print(f"Fetching Utah SNOTEL observations for {args.start} through {args.end}", flush=True)
    fetch_output = run_command(fetch_command)
    print(fetch_output, end="" if fetch_output.endswith("\n") else "\n", flush=True)

    load_command = [
        sys.executable, str(ROOT / "scripts" / "load_bigquery.py"),
        "snotel", str(args.output), "--project", args.project,
        "--dataset", args.dataset, "--station-table", args.station_table,
        "--daily-table", args.daily_table,
    ]
    if args.refresh_stations:
        load_command.append("--refresh-stations")

    print("Loading SNOTEL observations into BigQuery", flush=True)
    load_output = run_command(load_command)
    print(load_output, end="" if load_output.endswith("\n") else "\n", flush=True)
    print("SNOTEL backfill complete; rerunning replaces the same date partitions.", flush=True)


if __name__ == "__main__":
    main()
