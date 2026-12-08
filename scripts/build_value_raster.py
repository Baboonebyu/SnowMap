"""Pack one processed SNODAS CSV day into a palette-independent value raster."""

from __future__ import annotations

import argparse
import csv
from datetime import date
import json
from pathlib import Path
import struct
import zlib

ROOT = Path(__file__).resolve().parents[1]
MAGIC = b"SNVR"
RECORD = struct.Struct(">ddII")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", default="2026-10-31", help="Observation date (YYYY-MM-DD)")
    parser.add_argument("--input", type=Path, help="Processed SNODAS CSV; defaults to data/processed")
    parser.add_argument("--output", type=Path, help="Output .snvr file; defaults to value_rasters")
    args = parser.parse_args()

    observation_date = date.fromisoformat(args.date)
    compact_date = observation_date.strftime("%Y%m%d")
    source = args.input or ROOT / "data" / "processed" / f"snodas_utah_{compact_date}.csv"
    output = args.output or ROOT / "data" / "processed" / "value_rasters" / f"snodas_{compact_date}.snvr"

    records: list[tuple[float, float, int, int]] = []
    seen: set[str] = set()
    with source.open("r", newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        required = {"observation_date", "cell_id", "latitude", "longitude", "swe_mm", "snow_depth_mm"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"CSV is missing columns: {sorted(missing)}")
        for row_number, row in enumerate(reader, start=2):
            if row["observation_date"] != observation_date.isoformat():
                raise ValueError(f"CSV row {row_number} has a different observation date")
            cell_id = row["cell_id"]
            if cell_id in seen:
                raise ValueError(f"CSV row {row_number} duplicates cell {cell_id}")
            seen.add(cell_id)
            swe = int(row["swe_mm"] or 0)
            depth = int(row["snow_depth_mm"] or 0)
            if swe < 0 or depth < 0:
                raise ValueError(f"CSV row {row_number} has a negative snow value")
            if swe or depth:
                records.append((float(row["longitude"]), float(row["latitude"]), swe, depth))

    records.sort(key=lambda item: (item[1], item[0]))
    metadata = json.dumps({
        "date": observation_date.isoformat(),
        "record_count": len(records),
        "record_format": "longitude-f64,latitude-f64,swe-mm-u32,depth-mm-u32",
    }, separators=(",", ":")).encode("utf-8")
    payload = b"".join(RECORD.pack(*record) for record in records)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("wb") as target:
        target.write(MAGIC)
        target.write(struct.pack(">I", len(metadata)))
        target.write(metadata)
        target.write(zlib.compress(payload, level=9))
    print(f"Wrote {len(records):,} nonzero cells for {observation_date} to {output} ({output.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
