"""Serve the SnowMap site and read-only BigQuery API for local development."""

from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
from threading import Lock
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from google.cloud import bigquery

ROOT = Path(__file__).resolve().parents[1]
_data_cache_lock = Lock()
_data_cache_date: str | None = None
_data_cache_payload: dict[str, object] | None = None
_latest_available_date: str | None = None


class SnowMapHandler(SimpleHTTPRequestHandler):
    client: bigquery.Client
    table_prefix: str

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT / "web"), **kwargs)

    def send_json(self, payload: object, status: int = 200) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/dates":
            self.handle_dates()
        elif parsed.path == "/api/data":
            self.handle_data(parse_qs(parsed.query))
        else:
            super().do_GET()

    def handle_dates(self) -> None:
        global _latest_available_date
        query = f"""
            SELECT DISTINCT CAST(date AS STRING) AS date
            FROM `{self.table_prefix}.snodas_data_sandbox`
            ORDER BY date DESC
        """
        dates = [row.date for row in self.client.query(query).result()]
        with _data_cache_lock:
            _latest_available_date = dates[0] if dates else None
        self.send_json({"dates": dates})

    def handle_data(self, params: dict[str, list[str]]) -> None:
        global _data_cache_date, _data_cache_payload
        raw_date = (params.get("date") or [""])[0]
        try:
            selected_date = date.fromisoformat(raw_date)
        except ValueError:
            self.send_json({"error": "Provide a date in YYYY-MM-DD format."}, 400)
            return

        # Keep the newest available day's payload; older date requests do not
        # replace it.
        with _data_cache_lock:
            is_latest_date = raw_date == _latest_available_date
            if is_latest_date and _data_cache_date == raw_date and _data_cache_payload is not None:
                self.send_json(_data_cache_payload)
                return

            query = f"""
                SELECT c.long AS lon, c.lat AS lat,
                       COALESCE(d.swe, 0) AS swe,
                       COALESCE(d.snow_depth, 0) AS depth
                FROM `{self.table_prefix}.snodas_data_sandbox` AS d
                JOIN `{self.table_prefix}.snodas_cell` AS c ON c.id = d.cell_id
                WHERE d.date = @selected_date
                  AND (COALESCE(d.swe, 0) > 0 OR COALESCE(d.snow_depth, 0) > 0)
            """
            job_config = bigquery.QueryJobConfig(query_parameters=[
                bigquery.ScalarQueryParameter("selected_date", "DATE", selected_date)
            ])
            cells = [[row.lon, row.lat, row.swe, row.depth]
                     for row in self.client.query(query, job_config=job_config).result()]

            station_query = f"""
                SELECT s.station_name AS name, s.station_longitude AS lon,
                       s.station_latitude AS lat, COALESCE(d.swe_mm, 0) AS swe_mm
                FROM `{self.table_prefix}.snotel_daily` AS d
                JOIN `{self.table_prefix}.snotel_station` AS s USING (station_triplet)
                WHERE d.observation_date = @selected_date
                  AND s.station_longitude IS NOT NULL AND s.station_latitude IS NOT NULL
            """
            stations = [[row.name or "SNOTEL station", row.lon, row.lat,
                         (row.swe_mm or 0) / 25.4]
                        for row in self.client.query(station_query, job_config=job_config).result()]
            payload = {"date": selected_date.isoformat(), "cells": cells,
                       "snowCellCount": sum(1 for cell in cells if cell[2] > 0),
                       "stations": stations}
            if is_latest_date:
                _data_cache_date = raw_date
                _data_cache_payload = payload
        self.send_json(payload)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: localhost only)")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--project", default=os.getenv("SNOWMAP_GCP_PROJECT"),
                        help="Google Cloud project; otherwise uses ADC's configured project")
    parser.add_argument("--dataset", default=os.getenv("SNOWMAP_BIGQUERY_DATASET", "snowmap"))
    args = parser.parse_args()

    client = bigquery.Client(project=args.project) if args.project else bigquery.Client()
    handler = type("ConfiguredSnowMapHandler", (SnowMapHandler,), {
        "client": client,
        "table_prefix": f"{client.project}.{args.dataset}",
    })
    server = ThreadingHTTPServer((args.host, args.port), handler)
    print(f"SnowMap local site: http://{args.host}:{args.port}/")
    print(f"BigQuery source: {client.project}.{args.dataset}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopping SnowMap local server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
