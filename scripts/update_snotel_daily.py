"""Fetch and upload recent Utah SNOTEL data, resuming from BigQuery's latest date."""

from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path
import re
import subprocess
import sys

from google.api_core.exceptions import NotFound
from google.cloud import bigquery


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INITIAL_START = date(2025, 10, 1)
DEFAULT_OUTPUT = ROOT / "data" / "processed" / "snotel_daily_awdb.csv"
DEFAULT_METADATA = ROOT / "data" / "processed" / "snotel_stations_awdb.json"
IDENTIFIER = re.compile(r"^[A-Za-z0-9_-]+$")


def latest_loaded_date(project: str, dataset: str, table: str) -> date | None:
    """Return the latest observation date, or None when the table is absent/empty."""
    for value, label in ((project, "project"), (dataset, "dataset"), (table, "table")):
        if not IDENTIFIER.fullmatch(value):
            raise ValueError(f"Invalid BigQuery {label} identifier: {value!r}")

    client = bigquery.Client(project=project)
    table_id = f"{project}.{dataset}.{table}"
    try:
        client.get_table(table_id)
    except NotFound:
        return None

    result = next(iter(client.query(
        f"SELECT MAX(observation_date) AS latest_date FROM `{table_id}`"
    ).result()))
    latest = result.latest_date
    return latest.date() if hasattr(latest, "date") else latest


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
        # Avoid copying arbitrary subprocess stderr into cron logs.
        raise RuntimeError(f"Pipeline command failed with exit code {result.returncode}")
    return result.stdout


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="snowmap-515822")
    parser.add_argument("--dataset", default="snowmap")
    parser.add_argument("--daily-table", default="snotel_daily")
    parser.add_argument("--station-table", default="snotel_station")
    parser.add_argument(
        "--initial-start", type=date.fromisoformat, default=DEFAULT_INITIAL_START,
        help="Inclusive start date when the BigQuery daily table is missing or empty",
    )
    parser.add_argument(
        "--lookback-days", type=int, default=7,
        help="Refetch this many days before the latest loaded date to catch revisions (default: 7)",
    )
    parser.add_argument(
        "--end", type=date.fromisoformat, default=date.today() - timedelta(days=1),
        help="Inclusive end date; defaults to yesterday",
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--metadata-output", type=Path, default=DEFAULT_METADATA)
    parser.add_argument("--elements", default="WTEQ,SNWD")
    parser.add_argument("--refresh-stations", action="store_true")
    args = parser.parse_args()

    if args.lookback_days < 0:
        parser.error("--lookback-days must be zero or greater")
    latest = latest_loaded_date(args.project, args.dataset, args.daily_table)
    if latest is None:
        if args.end < args.initial_start:
            parser.error("--end must be on or after --initial-start when the table is empty")
        start = args.initial_start
        print(f"No existing daily observations; starting at {start}", flush=True)
    else:
        start = latest - timedelta(days=args.lookback_days)
        print(f"Latest loaded observation: {latest}; refreshing from {start}", flush=True)

    if start > args.end:
        print(f"No dates to update (end date is {args.end})", flush=True)
        return

    fetch_command = [
        sys.executable, str(ROOT / "scripts" / "fetch_awdb_snotel.py"),
        "--start", start.isoformat(), "--end", args.end.isoformat(),
        "--output", str(args.output), "--metadata-output", str(args.metadata_output),
        "--elements", args.elements, "--include-inactive",
    ]
    print(f"Fetching Utah SNOTEL observations from {start} through {args.end}", flush=True)
    output = run_command(fetch_command)
    print(output, end="" if output.endswith("\n") else "\n", flush=True)

    load_command = [
        sys.executable, str(ROOT / "scripts" / "load_bigquery.py"),
        "snotel", str(args.output), "--project", args.project,
        "--dataset", args.dataset, "--station-table", args.station_table,
        "--daily-table", args.daily_table,
    ]
    if args.refresh_stations:
        load_command.append("--refresh-stations")
    print("Loading SNOTEL observations into BigQuery", flush=True)
    output = run_command(load_command)
    print(output, end="" if output.endswith("\n") else "\n", flush=True)
    print(f"Daily update complete: {start} through {args.end}", flush=True)


if __name__ == "__main__":
    main()
