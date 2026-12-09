"""Build missing Cloud Storage value rasters from NSIDC archives without loading BigQuery."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
import csv
import json
from pathlib import Path
import struct
import subprocess
import sys
from threading import Lock

from google.cloud import bigquery, storage

from backfill_snodas import DEFAULT_BOUNDARY, DEFAULT_PROCESSED_DIR, DEFAULT_RAW_DIR, process_day

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RASTER_DIR = ROOT / "data" / "processed" / "value_rasters"
DEFAULT_MANIFEST = ROOT / "data" / "processed" / "value_raster_source_manifest.csv"
MANIFEST_FIELDS = ("date", "status", "record_count", "object", "error")


def read_manifest(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {}
    with path.open("r", newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != list(MANIFEST_FIELDS):
            raise ValueError(f"Source raster manifest has an unexpected schema: {path}")
        return {row["date"]: row for row in reader}


def write_manifest(path: Path, rows: dict[str, dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=MANIFEST_FIELDS)
        writer.writeheader()
        writer.writerows(rows[key] for key in sorted(rows))


def observation_dates(args: argparse.Namespace) -> list[date]:
    table_id = f"{args.project}.{args.dataset}.{args.table}"
    query = f"SELECT DISTINCT date FROM `{table_id}` ORDER BY date"
    config = bigquery.QueryJobConfig(maximum_bytes_billed=args.max_date_query_bytes)
    client = bigquery.Client(project=args.project, location="US")
    dates = [row.date for row in client.query(query, job_config=config, location="US").result()]
    if args.start:
        dates = [day for day in dates if day >= args.start]
    if args.end:
        dates = [day for day in dates if day <= args.end]
    return dates


def record_result(day: date, status: str, count: int, object_name: str,
                  error: str = "") -> dict[str, str]:
    return {
        "date": day.isoformat(), "status": status, "record_count": str(count),
        "object": object_name, "error": error,
    }


def process_source_date(day: date, index: int, total: int, args: argparse.Namespace,
                        process_args: argparse.Namespace,
                        bucket: storage.Bucket,
                        manifest: dict[str, dict[str, str]],
                        manifest_lock: Lock) -> tuple[date, str]:
    day_key = day.isoformat()
    object_name = f"snodas_{day:%Y%m%d}.snvr"
    result, csv_path = process_day(day, index, total, process_args)
    if result["status"] != "extracted" or csv_path is None:
        status = result["status"]
        with manifest_lock:
            manifest[day_key] = record_result(day, status, 0, object_name)
            write_manifest(args.manifest, manifest)
        return day, status

    raster_path = args.raster_dir / object_name
    try:
        args.raster_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            sys.executable, str(ROOT / "scripts" / "build_value_raster.py"),
            "--date", day_key, "--input", str(csv_path), "--output", str(raster_path),
        ], cwd=ROOT, check=True)
        with raster_path.open("rb") as raster_file:
            header = raster_file.read(8)
            metadata_length = struct.unpack_from(">I", header, 4)[0]
            metadata = json.loads(raster_file.read(metadata_length).decode("utf-8"))
        record_count = int(metadata["record_count"])
        bucket.blob(object_name).upload_from_filename(
            raster_path, content_type="application/octet-stream"
        )
        with manifest_lock:
            manifest[day_key] = record_result(day, "uploaded", record_count, object_name)
            write_manifest(args.manifest, manifest)
        print(f"{day_key}: uploaded gs://{bucket.name}/{object_name}", flush=True)
        if not args.keep_csv:
            csv_path.unlink(missing_ok=True)
        return day, "uploaded"
    except Exception as error:
        with manifest_lock:
            manifest[day_key] = record_result(day, "failed", 0, object_name,
                                              type(error).__name__)
            write_manifest(args.manifest, manifest)
        print(f"{day_key}: source raster build/upload failed ({type(error).__name__})",
              flush=True)
        return day, "failed"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="snowmap-515822")
    parser.add_argument("--dataset", default="snowmap")
    parser.add_argument("--table", default="snodas_data_sandbox")
    parser.add_argument("--bucket", required=True, help="Destination Cloud Storage bucket")
    parser.add_argument("--start", type=date.fromisoformat,
                        help="Optional first observation date to include")
    parser.add_argument("--end", type=date.fromisoformat,
                        help="Optional last observation date to include")
    parser.add_argument("--exclude-months", default="7,8,9",
                        help="Comma-separated month numbers to skip (default: 7,8,9)")
    parser.add_argument("--boundary-zip", type=Path, default=DEFAULT_BOUNDARY)
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    parser.add_argument("--processed-dir", type=Path, default=DEFAULT_PROCESSED_DIR)
    parser.add_argument("--raster-dir", type=Path, default=DEFAULT_RASTER_DIR)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--max-date-query-bytes", type=int, default=1024 ** 3,
                        help="Bytes billed ceiling for the single date-list query (default: 1 GiB)")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--keep-archives", action="store_true",
                        help="Keep newly downloaded source archives after processing")
    parser.add_argument("--keep-csv", action="store_true",
                        help="Keep extracted CSV files after successful raster uploads")
    parser.add_argument("--process", action="store_true",
                        help="Download/extract missing sources and upload missing rasters")
    args = parser.parse_args()

    if args.end and args.start and args.end < args.start:
        parser.error("--end must be on or after --start")
    if args.max_date_query_bytes < 1:
        parser.error("--max-date-query-bytes must be positive")
    try:
        excluded_months = {int(value) for value in args.exclude_months.split(",") if value}
    except ValueError:
        parser.error("--exclude-months must be comma-separated month numbers")
    if any(month < 1 or month > 12 for month in excluded_months):
        parser.error("--exclude-months values must be between 1 and 12")
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    if args.process and not args.boundary_zip.is_file():
        parser.error(f"Boundary ZIP does not exist: {args.boundary_zip}")

    all_dates = observation_dates(args)
    dates = [day for day in all_dates if day.month not in excluded_months]
    storage_client = storage.Client(project=args.project)
    bucket = storage_client.bucket(args.bucket)
    existing = {
        blob.name for blob in storage_client.list_blobs(args.bucket, prefix="snodas_")
        if blob.name.endswith(".snvr")
    }
    pending = [day for day in dates if f"snodas_{day:%Y%m%d}.snvr" not in existing]
    print(f"BigQuery date-list query returned {len(all_dates)} observation dates.")
    print(f"Skipped {len(all_dates) - len(dates)} dates in excluded months: "
          f"{','.join(str(month) for month in sorted(excluded_months))}.")
    print(f"{len(existing)} rasters are already in gs://{args.bucket}/; "
          f"{len(pending)} dates need rasters.")
    if not args.process:
        print("No downloads or uploads made. Add --process to build the missing rasters.")
        return
    if not pending:
        return

    args.raw_dir.mkdir(parents=True, exist_ok=True)
    args.processed_dir.mkdir(parents=True, exist_ok=True)
    manifest = read_manifest(args.manifest)
    process_args = argparse.Namespace(
        raw_dir=args.raw_dir,
        processed_dir=args.processed_dir,
        boundary_zip=args.boundary_zip,
        keep_archives=args.keep_archives,
    )
    manifest_lock = Lock()
    outcomes: list[tuple[date, str]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(process_source_date, day, index, len(pending), args,
                            process_args, bucket, manifest, manifest_lock): day
            for index, day in enumerate(pending, start=1)
        }
        for future in as_completed(futures):
            outcomes.append(future.result())

    uploaded = sum(status == "uploaded" for _, status in outcomes)
    missing = sum(status == "missing_source" for _, status in outcomes)
    failed = sum(status == "failed" or status.startswith("failed_")
                 for _, status in outcomes)
    print(f"Source backfill finished: {uploaded} uploaded, {missing} source archives missing, "
          f"{failed} failed. Manifest: {args.manifest}")
    if failed:
        raise SystemExit("Some raster builds/uploads failed; see the manifest and rerun")


if __name__ == "__main__":
    main()
