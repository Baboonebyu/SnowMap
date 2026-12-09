"""Build and upload palette-independent rasters from processed SNODAS CSV files."""

from __future__ import annotations

import argparse
import csv
from datetime import date, datetime
from pathlib import Path
import re
import subprocess
import sys

from google.cloud import storage

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROCESSED_DIR = ROOT / "data" / "processed" / "snodas"
DEFAULT_RASTER_DIR = ROOT / "data" / "processed" / "value_rasters"
DEFAULT_MANIFEST = ROOT / "data" / "processed" / "value_raster_upload_manifest.csv"
MANIFEST_FIELDS = ("date", "status", "source_csv", "object")
DATE_FILE_PATTERN = re.compile(r"^snodas_utah_(\d{8})\.csv$")


def read_manifest(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {}
    with path.open("r", newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != list(MANIFEST_FIELDS):
            raise ValueError(f"Raster upload manifest has an unexpected schema: {path}")
        return {row["date"]: row for row in reader}


def write_manifest(path: Path, rows: dict[str, dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=MANIFEST_FIELDS)
        writer.writeheader()
        writer.writerows(rows[key] for key in sorted(rows))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True, help="Destination Cloud Storage bucket name")
    parser.add_argument("--processed-dir", type=Path, default=DEFAULT_PROCESSED_DIR)
    parser.add_argument("--raster-dir", type=Path, default=DEFAULT_RASTER_DIR)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--date", dest="dates", action="append", type=date.fromisoformat,
                        help="Upload only this date (YYYY-MM-DD); may be repeated")
    args = parser.parse_args()

    if args.dates:
        csv_files = [args.processed_dir / f"snodas_utah_{day:%Y%m%d}.csv"
                     for day in sorted(set(args.dates))]
        missing = [path for path in csv_files if not path.is_file()]
        if missing:
            parser.error("Processed CSV not found for requested date(s): "
                         + ", ".join(path.name for path in missing))
    else:
        csv_files = sorted(args.processed_dir.glob("snodas_utah_*.csv"))
    if not csv_files:
        parser.error(f"No processed SNODAS CSV files found in {args.processed_dir}")

    records = read_manifest(args.manifest)
    client = storage.Client()
    output_dir = args.raster_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    failures = 0

    for csv_path in csv_files:
        match = DATE_FILE_PATTERN.fullmatch(csv_path.name)
        if not match:
            continue
        day = datetime.strptime(match.group(1), "%Y%m%d").date()
        day_key = day.isoformat()
        object_name = f"snodas_{day:%Y%m%d}.snvr"
        raster_path = output_dir / object_name
        command = [
            sys.executable, str(ROOT / "scripts" / "build_value_raster.py"),
            "--date", day_key, "--input", str(csv_path), "--output", str(raster_path),
        ]
        try:
            subprocess.run(command, cwd=ROOT, check=True)
            client.bucket(args.bucket).blob(object_name).upload_from_filename(
                raster_path, content_type="application/octet-stream"
            )
            records[day_key] = {
                "date": day_key, "status": "uploaded",
                "source_csv": csv_path.name, "object": object_name,
            }
            print(f"{day_key}: uploaded gs://{args.bucket}/{object_name}", flush=True)
        except Exception as error:
            failures += 1
            records[day_key] = {
                "date": day_key, "status": f"failed_{type(error).__name__}",
                "source_csv": csv_path.name, "object": object_name,
            }
            print(f"{day_key}: upload failed ({type(error).__name__})", flush=True)
        finally:
            write_manifest(args.manifest, records)

    if failures:
        raise SystemExit(f"{failures} value raster(s) failed; see {args.manifest}")


if __name__ == "__main__":
    main()
