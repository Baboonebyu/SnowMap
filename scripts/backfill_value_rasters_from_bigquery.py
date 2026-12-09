"""Create and upload one .snvr raster per BigQuery SNODAS observation date."""

from __future__ import annotations

import argparse
import csv
from datetime import date
import json
from pathlib import Path
import re
import struct
import zlib

from google.cloud import bigquery, storage

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = ROOT / "data" / "processed" / "value_rasters"
DEFAULT_MANIFEST = ROOT / "data" / "processed" / "value_raster_bigquery_manifest.csv"
MANIFEST_FIELDS = ("date", "status", "record_count", "object", "error")
MAGIC = b"SNVR"
RECORD = struct.Struct(">ddII")


def read_manifest(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {}
    with path.open("r", newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != list(MANIFEST_FIELDS):
            raise ValueError(f"Raster manifest has an unexpected schema: {path}")
        return {row["date"]: row for row in reader}


def write_manifest(path: Path, rows: dict[str, dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=MANIFEST_FIELDS)
        writer.writeheader()
        writer.writerows(rows[key] for key in sorted(rows))


def raster_bytes(day: date, cells: list[tuple[float, float, int, int]]) -> bytes:
    metadata = json.dumps({
        "date": day.isoformat(),
        "record_count": len(cells),
        "record_format": "longitude-f64,latitude-f64,swe-mm-u32,depth-mm-u32",
    }, separators=(",", ":")).encode("utf-8")
    payload = b"".join(RECORD.pack(*cell) for cell in cells)
    return MAGIC + struct.pack(">I", len(metadata)) + metadata + zlib.compress(payload, level=9)


def upload_day(day: date, cells: list[tuple[float, float, int, int]], output_dir: Path,
               bucket: storage.Bucket, manifest_path: Path,
               manifest: dict[str, dict[str, str]]) -> bool:
    day_key = day.isoformat()
    object_name = f"snodas_{day:%Y%m%d}.snvr"
    output_path = output_dir / object_name
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(raster_bytes(day, cells))
        bucket.blob(object_name).upload_from_filename(
            output_path, content_type="application/octet-stream"
        )
        manifest[day_key] = {
            "date": day_key, "status": "uploaded", "record_count": str(len(cells)),
            "object": object_name, "error": "",
        }
        print(f"{day_key}: uploaded gs://{bucket.name}/{object_name} "
              f"({len(cells):,} cells)", flush=True)
        return True
    except Exception as error:
        manifest[day_key] = {
            "date": day_key, "status": "failed", "record_count": str(len(cells)),
            "object": object_name, "error": type(error).__name__,
        }
        print(f"{day_key}: raster upload failed ({type(error).__name__})", flush=True)
        return False
    finally:
        write_manifest(manifest_path, manifest)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="snowmap-515822")
    parser.add_argument("--dataset", default="snowmap")
    parser.add_argument("--table", default="snodas_data_sandbox")
    parser.add_argument("--bucket", required=True, help="Destination Cloud Storage bucket")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--max-billed-bytes", type=int, default=10 * 1024 ** 3,
                        help="BigQuery bytes-billed ceiling for the upload run (default: 10 GiB)")
    parser.add_argument("--upload", action="store_true",
                        help="Run the query and upload rasters; without this flag only dry-run")
    args = parser.parse_args()

    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.project):
        parser.error("Invalid project identifier")
    if not re.fullmatch(r"[A-Za-z0-9_]+", args.dataset):
        parser.error("Invalid dataset identifier")
    if not re.fullmatch(r"[A-Za-z0-9_]+", args.table):
        parser.error("Invalid table identifier")
    if args.max_billed_bytes < 1:
        parser.error("--max-billed-bytes must be positive")

    table_id = f"{args.project}.{args.dataset}.{args.table}"
    cell_table_id = f"{args.project}.{args.dataset}.snodas_cell"
    query = f"""
        SELECT d.date AS observation_date, c.long AS lon, c.lat AS lat,
               COALESCE(d.swe, 0) AS swe,
               COALESCE(d.snow_depth, 0) AS depth
        FROM `{table_id}` AS d
        JOIN `{cell_table_id}` AS c ON c.id = d.cell_id
        WHERE COALESCE(d.swe, 0) > 0 OR COALESCE(d.snow_depth, 0) > 0
        ORDER BY d.date
    """

    client = bigquery.Client(project=args.project, location="US")
    dry_run = client.query(query, job_config=bigquery.QueryJobConfig(
        dry_run=True, use_query_cache=False
    ), location="US")
    estimated_bytes = dry_run.total_bytes_processed or 0
    print(f"Estimated bytes processed: {estimated_bytes:,} "
          f"({estimated_bytes / 1024 ** 3:.2f} GiB)")
    print(f"Maximum bytes billed for upload: {args.max_billed_bytes:,} "
          f"({args.max_billed_bytes / 1024 ** 3:.2f} GiB)")
    if not args.upload:
        print("Dry run only. Add --upload to create and upload the rasters.")
        return
    if estimated_bytes > args.max_billed_bytes:
        raise SystemExit("Dry-run estimate exceeds --max-billed-bytes; no upload was started")

    dates_query = f"""
        SELECT DISTINCT date AS observation_date
        FROM `{table_id}`
        ORDER BY observation_date
    """
    capped_config = bigquery.QueryJobConfig(maximum_bytes_billed=args.max_billed_bytes)
    dates = [row.observation_date for row in client.query(
        dates_query, job_config=capped_config, location="US"
    ).result()]
    manifest = read_manifest(args.manifest)
    bucket = storage.Client(project=args.project).bucket(args.bucket)
    output_dir = args.output_dir
    failures = 0
    date_index = 0
    current_date: date | None = None
    current_cells: list[tuple[float, float, int, int]] = []
    processed_dates: set[date] = set()

    def flush_current() -> None:
        nonlocal failures
        if current_date is not None:
            if not upload_day(current_date, current_cells, output_dir, bucket,
                              args.manifest, manifest):
                failures += 1
            processed_dates.add(current_date)

    query_job = client.query(query, job_config=capped_config, location="US")
    for row in query_job.result(page_size=50_000):
        if current_date != row.observation_date:
            flush_current()
            current_date = row.observation_date
            current_cells = []
        current_cells.append((row.lon, row.lat, int(row.swe or 0), int(row.depth or 0)))
    flush_current()

    for day in dates:
        if day not in processed_dates:
            if not upload_day(day, [], output_dir, bucket, args.manifest, manifest):
                failures += 1

    print(f"Finished {len(dates)} dates; {failures} raster uploads failed")
    if failures:
        raise SystemExit(f"Check {args.manifest} and rerun the dry-run/upload commands")


if __name__ == "__main__":
    main()
