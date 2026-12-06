"""Create a compact browser payload from one processed SNODAS/SNOTEL day."""

import argparse
import csv
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", default="2026-10-31")
    parser.add_argument("--output", type=Path, default=Path("web/snow-data.js"))
    args = parser.parse_args()
    compact_date = args.date.replace("-", "")
    grid_path = Path(f"data/processed/snodas_utah_{compact_date}.csv")
    station_path = Path(f"data/processed/snotel_utah_{args.date}.csv")

    cells = []
    snow_cell_count = 0
    with grid_path.open(newline="", encoding="utf-8") as source:
        for row in csv.DictReader(source):
            swe, depth = int(row["swe_mm"] or 0), int(row["snow_depth_mm"] or 0)
            if swe > 0:
                snow_cell_count += 1
            if swe or depth:
                cells.append([
                    float(row["longitude"]), float(row["latitude"]), swe, depth
                ])

    stations = []
    with station_path.open(newline="", encoding="utf-8") as source:
        for row in csv.DictReader(source):
            stations.append([
                row["station_name"], float(row["station_longitude"]),
                float(row["station_latitude"]), float(row["swe_in"] or 0)
            ])

    payload = {"date": args.date, "cells": cells, "snowCellCount": snow_cell_count, "stations": stations}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        "window.snowMapData = " + json.dumps(payload, separators=(",", ":")) + ";\n",
        encoding="utf-8",
    )
    print(f"Wrote {len(cells):,} nonzero grid cells and {len(stations)} stations to {args.output}")


if __name__ == "__main__":
    main()
