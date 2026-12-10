"""Serve the SnowMap site and read-only BigQuery API for local development."""

from __future__ import annotations

import argparse
from datetime import date
import json
import math
import os
from pathlib import Path
import re
import struct
from statistics import median
from threading import Lock
from time import monotonic
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import zlib

from google.cloud import bigquery
from google.cloud import storage
from google.api_core.exceptions import NotFound

ROOT = Path(__file__).resolve().parents[1]
GRID_CELL_LON = 1 / 120
GRID_CELL_LAT = 1 / 120
METRIC_RANGES = {"depth": 2400, "swe": 950}
PALETTES = {
    "classic": ["#f4f9fd", "#e3f1f9", "#cee5f3", "#b4d7eb", "#95c5e2", "#73aed2", "#5497c0", "#3c7faa", "#2d6891", "#24527a", "#193e60"],
    "arctic": ["#f4fcff", "#dcf5fb", "#bceaf3", "#92d7e8", "#65bfdc", "#3ca3cc", "#2887b5", "#246a99", "#22527d", "#1c3e62", "#132b49"],
    "spectrum": ["#f7fbff", "#e0eff8", "#c4e0ef", "#9ccbe1", "#70b2cf", "#4d98b3", "#438b82", "#73a65b", "#b5b547", "#e2a83b", "#c9692f"],
    "warm": ["#fffdf5", "#fff4c2", "#ffe38a", "#ffca61", "#ffab48", "#f8873c", "#e96736", "#ce4838", "#ad303d", "#84243e", "#581d3b"],
}
_cache_lock = Lock()
_cache_date: str | None = None
_cache_cells: list[tuple[float, float, int, int]] | None = None
_latest_available_date: str | None = None
_available_dates: list[str] | None = None
_available_dates_expires = 0.0
_raster_cache: dict[str, list[tuple[float, float, int, int]]] = {}
_data_cache: dict[str, tuple[float, dict[str, object]]] = {}
VALUE_RASTER_MAGIC = b"SNVR"
VALUE_RASTER_RECORD = struct.Struct(">ddII")
DATE_CACHE_SECONDS = 300
DATA_CACHE_SECONDS = 300
MAX_RASTER_CACHE_DATES = 3


def png_chunk(name: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data) & 0xFFFFFFFF)


def mercator_y(latitude: float) -> float:
    latitude = max(-85.05112878, min(85.05112878, latitude))
    radians = math.radians(latitude)
    return math.degrees(math.log(math.tan(math.pi / 4 + radians / 2)))


def inverse_mercator_y(projected_y: float) -> float:
    radians = math.radians(projected_y)
    return math.degrees(2 * math.atan(math.exp(radians)) - math.pi / 2)


def make_raster(cells: list[tuple[float, float, int, int]], metric: str,
                palette: str) -> tuple[bytes, tuple[float, float, float, float]] | None:
    colors = PALETTES[palette]
    value_index = 2 if metric == "swe" else 3
    max_value = METRIC_RANGES[metric]
    active = [cell for cell in cells if cell[value_index] > 0]
    if not active:
        return None

    min_lon = min(cell[0] for cell in active)
    max_lon = max(cell[0] for cell in active)
    min_lat = min(cell[1] for cell in active)
    max_lat = max(cell[1] for cell in active)
    width = max(1, round((max_lon - min_lon) / GRID_CELL_LON) + 1)
    north_y = mercator_y(max_lat + GRID_CELL_LAT / 2)
    south_y = mercator_y(min_lat - GRID_CELL_LAT / 2)
    projected_cell_height = mercator_y(min_lat + GRID_CELL_LAT / 2) - south_y
    height = max(1, math.ceil((north_y - south_y) / projected_cell_height))
    pixels = bytearray(width * height * 4)
    projected_height = north_y - south_y
    for lon, lat, swe, depth in active:
        value = swe if metric == "swe" else depth
        col = round((lon - min_lon) / GRID_CELL_LON)
        cell_north_y = mercator_y(lat + GRID_CELL_LAT / 2)
        cell_south_y = mercator_y(lat - GRID_CELL_LAT / 2)
        row_start = max(0, math.ceil((north_y - cell_north_y) / projected_height * height - 0.5))
        row_stop = min(height, math.ceil((north_y - cell_south_y) / projected_height * height - 0.5))
        color_index = sum(value > max_value * (index + 1) / (len(colors) - 1)
                          for index in range(len(colors) - 1))
        color = bytes.fromhex(colors[color_index][1:])
        for row in range(row_start, row_stop):
            offset = (row * width + col) * 4
            pixels[offset:offset + 4] = color + b"\xff"

    scanlines = b"".join(b"\x00" + pixels[row * width * 4:(row + 1) * width * 4]
                          for row in range(height))
    ihdr = struct.pack(">2I5B", width, height, 8, 6, 0, 0, 0)
    png = (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", ihdr)
           + png_chunk(b"IDAT", zlib.compress(scanlines, 6))
           + png_chunk(b"IEND", b""))
    bounds = (min_lon - GRID_CELL_LON / 2, inverse_mercator_y(south_y),
              max_lon + GRID_CELL_LON / 2, inverse_mercator_y(north_y))
    return png, bounds


class SnowMapHandler(SimpleHTTPRequestHandler):
    client: bigquery.Client
    storage_client: storage.Client | None
    table_prefix: str
    raster_bucket: str | None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT / "web"), **kwargs)

    def send_json(self, payload: object, status: int = 200,
                  cache_control: str = "no-store") -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self.end_headers()
        self.wfile.write(body)

    def send_png(self, png: bytes, bounds: tuple[float, float, float, float]) -> None:
        body = png
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "public, max-age=86400")
        self.send_header("X-Grid-West", str(bounds[0]))
        self.send_header("X-Grid-South", str(bounds[1]))
        self.send_header("X-Grid-East", str(bounds[2]))
        self.send_header("X-Grid-North", str(bounds[3]))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        if parsed.path == "/config/map-config.local.js" and os.getenv("SNOWMAP_GOOGLE_MAPS_API_KEY"):
            body = ("window.GOOGLE_MAPS_API_KEY = "
                    f"{json.dumps(os.environ['SNOWMAP_GOOGLE_MAPS_API_KEY'])};\n").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "public, max-age=300")
            self.end_headers()
            self.wfile.write(body)
        elif parsed.path == "/api/dates":
            self.handle_dates()
        elif parsed.path == "/api/status":
            self.handle_status()
        elif parsed.path == "/api/data":
            self.handle_data(params)
        elif parsed.path == "/api/raster":
            self.handle_raster(params)
        elif parsed.path == "/api/cell":
            self.handle_cell(params)
        else:
            super().do_GET()

    def handle_dates(self) -> None:
        # Keep filtering server-side cached, but let deploys immediately change the public date list.
        self.send_json({"dates": self.available_dates()})

    def available_dates(self) -> list[str]:
        global _available_dates, _available_dates_expires, _latest_available_date
        with _cache_lock:
            if _available_dates is not None and monotonic() < _available_dates_expires:
                return _available_dates
            query = f"""
                SELECT DISTINCT CAST(date AS STRING) AS date
                FROM `{self.table_prefix}.snodas_data_sandbox`
                ORDER BY date DESC
            """
            dates = [row.date for row in self.client.query(query).result()]
            if self.raster_bucket:
                stored_raster_dates = set()
                for blob in self.storage_client.list_blobs(
                        self.raster_bucket, prefix="snodas_"):
                    match = re.fullmatch(r"snodas_(\d{4})(\d{2})(\d{2})\.snvr", blob.name)
                    if match:
                        stored_raster_dates.add("-".join(match.groups()))
                dates = [day for day in dates if day in stored_raster_dates]
            _available_dates = dates
            _available_dates_expires = monotonic() + DATE_CACHE_SECONDS
            _latest_available_date = dates[0] if dates else None
            return dates

    def require_available_date(self, selected_date: date) -> bool:
        if selected_date.isoformat() in self.available_dates():
            return True
        self.send_json({"error": "No SNODAS observations are available for this date."}, 404)
        return False

    def handle_status(self) -> None:
        query = f"""
            SELECT
              (SELECT CAST(MAX(date) AS STRING)
               FROM `{self.table_prefix}.snodas_data_sandbox`) AS snodas_date,
              (SELECT CAST(MAX(observation_date) AS STRING)
               FROM `{self.table_prefix}.snotel_daily`) AS snotel_date
        """
        row = next(iter(self.client.query(query).result()))
        self.send_json({"snodasDate": row.snodas_date, "snotelDate": row.snotel_date},
                       cache_control="public, max-age=300")

    def parse_date(self, params: dict[str, list[str]]) -> date | None:
        raw_date = (params.get("date") or [""])[0]
        try:
            selected_date = date.fromisoformat(raw_date)
        except ValueError:
            self.send_json({"error": "Provide a date in YYYY-MM-DD format."}, 400)
            return None
        if selected_date.isoformat() != raw_date:
            self.send_json({"error": "Provide a date in YYYY-MM-DD format."}, 400)
            return None
        if not self.require_available_date(selected_date):
            return None
        return selected_date

    def fetch_cells(self, selected_date: date) -> list[tuple[float, float, int, int]]:
        query = f"""
            SELECT c.long AS lon, c.lat AS lat,
                   COALESCE(d.swe, 0) AS swe,
                   COALESCE(d.snow_depth, 0) AS depth
            FROM `{self.table_prefix}.snodas_data_sandbox` AS d
            JOIN `{self.table_prefix}.snodas_cell` AS c ON c.id = d.cell_id
            WHERE d.date = @selected_date
              AND (COALESCE(d.swe, 0) > 0 OR COALESCE(d.snow_depth, 0) > 0)
        """
        config = bigquery.QueryJobConfig(query_parameters=[
            bigquery.ScalarQueryParameter("selected_date", "DATE", selected_date)
        ])
        return [(row.lon, row.lat, row.swe, row.depth)
                for row in self.client.query(query, job_config=config).result()]

    def value_raster_path(self, selected_date: date) -> Path:
        return ROOT / "data" / "processed" / "value_rasters" / f"snodas_{selected_date:%Y%m%d}.snvr"

    def read_value_raster(self, selected_date: date) -> list[tuple[float, float, int, int]] | None:
        raw_date = selected_date.isoformat()
        with _cache_lock:
            cached = _raster_cache.get(raw_date)
            if cached is not None:
                return cached

        path = self.value_raster_path(selected_date)
        if self.raster_bucket:
            blob_name = f"snodas_{selected_date:%Y%m%d}.snvr"
            try:
                raw = self.storage_client.bucket(self.raster_bucket).blob(blob_name).download_as_bytes()
            except NotFound:
                return None
        else:
            if not path.is_file():
                return None
            raw = path.read_bytes()
        if len(raw) < 8 or raw[:4] != VALUE_RASTER_MAGIC:
            raise ValueError(f"Invalid value raster file: {path}")
        metadata_length = struct.unpack_from(">I", raw, 4)[0]
        metadata_end = 8 + metadata_length
        metadata = json.loads(raw[8:metadata_end].decode("utf-8"))
        if metadata.get("date") != selected_date.isoformat():
            raise ValueError(f"Value raster date does not match its filename: {path}")
        payload = zlib.decompress(raw[metadata_end:])
        expected_length = metadata["record_count"] * VALUE_RASTER_RECORD.size
        if len(payload) != expected_length:
            raise ValueError(f"Value raster record length is invalid: {path}")
        records = list(VALUE_RASTER_RECORD.iter_unpack(payload))
        with _cache_lock:
            _raster_cache[raw_date] = records
            while len(_raster_cache) > MAX_RASTER_CACHE_DATES:
                _raster_cache.pop(next(iter(_raster_cache)))
        return records

    def query_cells(self, selected_date: date) -> list[tuple[float, float, int, int]]:
        global _cache_date, _cache_cells
        precomputed = self.read_value_raster(selected_date)
        if precomputed is not None:
            return precomputed
        if self.raster_bucket:
            raise FileNotFoundError(f"No value raster is available for {selected_date}.")
        raw_date = selected_date.isoformat()
        with _cache_lock:
            is_latest_date = raw_date == _latest_available_date
            if is_latest_date and _cache_date == raw_date and _cache_cells is not None:
                return _cache_cells
            if is_latest_date:
                cells = self.fetch_cells(selected_date)
                _cache_date, _cache_cells = raw_date, cells
                return cells
        return self.fetch_cells(selected_date)

    def handle_data(self, params: dict[str, list[str]]) -> None:
        selected_date = self.parse_date(params)
        if selected_date is None:
            return
        cache_key = selected_date.isoformat()
        with _cache_lock:
            cached = _data_cache.get(cache_key)
            cached_payload = (cached[1] if cached is not None and monotonic() < cached[0]
                              else None)
        if cached_payload is not None:
            self.send_json(cached_payload, cache_control=f"public, max-age={DATA_CACHE_SECONDS}")
            return
        cells = self.query_cells(selected_date)
        swe_values = [cell[2] for cell in cells]
        depth_values = [cell[3] for cell in cells]
        date_param = bigquery.ScalarQueryParameter("selected_date", "DATE", selected_date)
        config = bigquery.QueryJobConfig(query_parameters=[date_param])
        station_query = f"""
            SELECT s.station_name AS name, s.station_longitude AS lon,
                   s.station_latitude AS lat, s.station_elevation_ft AS elevation_ft,
                   d.swe_mm AS swe_mm,
                   d.snow_depth_mm AS snow_depth_mm
            FROM `{self.table_prefix}.snotel_daily` AS d
            JOIN `{self.table_prefix}.snotel_station` AS s USING (station_triplet)
            WHERE d.observation_date = @selected_date
              AND s.station_longitude IS NOT NULL AND s.station_latitude IS NOT NULL
        """
        stations = [[row.name or "SNOTEL station", row.lon, row.lat,
                     row.swe_mm, row.snow_depth_mm, row.elevation_ft]
                    for row in self.client.query(station_query, job_config=config).result()]
        payload = {
            "date": selected_date.isoformat(),
            "cellCount": len(cells),
            "sweCount": sum(value > 0 for value in swe_values),
            "depthCount": sum(value > 0 for value in depth_values),
            "medianSwe": median(swe_values) if swe_values else 0,
            "medianDepth": median(depth_values) if depth_values else 0,
            "stations": stations,
        }
        with _cache_lock:
            _data_cache[cache_key] = (monotonic() + DATA_CACHE_SECONDS, payload)
            while len(_data_cache) > 64:
                _data_cache.pop(next(iter(_data_cache)))
        self.send_json(payload, cache_control=f"public, max-age={DATA_CACHE_SECONDS}")

    def handle_raster(self, params: dict[str, list[str]]) -> None:
        selected_date = self.parse_date(params)
        if selected_date is None:
            return
        metric = (params.get("metric") or ["depth"])[0]
        palette = (params.get("palette") or ["classic"])[0]
        if metric not in METRIC_RANGES or palette not in PALETTES:
            self.send_json({"error": "Unsupported metric or color palette."}, 400)
            return
        try:
            cells = self.query_cells(selected_date)
        except FileNotFoundError:
            self.send_json({"error": "Snow raster is not available for this date yet."}, 503,
                           cache_control="public, max-age=60")
            return
        rendered = make_raster(cells, metric, palette)
        if rendered is None:
            self.send_response(204)
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            return
        self.send_png(rendered[0], rendered[1])

    def handle_cell(self, params: dict[str, list[str]]) -> None:
        selected_date = self.parse_date(params)
        if selected_date is None:
            return
        metric = (params.get("metric") or ["depth"])[0]
        if metric not in METRIC_RANGES:
            self.send_json({"error": "Unsupported metric."}, 400)
            return
        try:
            lat = float((params.get("lat") or [""])[0])
            lon = float((params.get("lng") or [""])[0])
        except ValueError:
            self.send_json({"error": "Provide valid latitude and longitude values."}, 400)
            return
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            self.send_json({"error": "Latitude or longitude is out of range."}, 400)
            return

        match = None
        raw_date = selected_date.isoformat()
        value_cells = self.read_value_raster(selected_date)
        value_raster_exists = value_cells is not None
        if self.raster_bucket and not value_raster_exists:
            self.send_json({"error": "Snow raster is not available for this date yet."}, 503,
                           cache_control="public, max-age=60")
            return
        if value_raster_exists:
            match = min((cell for cell in value_cells
                         if abs(cell[0] - lon) <= GRID_CELL_LON / 2
                         and abs(cell[1] - lat) <= GRID_CELL_LAT / 2),
                        key=lambda cell: (cell[0] - lon) ** 2 + (cell[1] - lat) ** 2,
                        default=None)
        else:
            with _cache_lock:
                if raw_date == _cache_date and _cache_cells is not None:
                    match = min((cell for cell in _cache_cells
                                 if abs(cell[0] - lon) <= GRID_CELL_LON / 2
                                 and abs(cell[1] - lat) <= GRID_CELL_LAT / 2),
                                key=lambda cell: (cell[0] - lon) ** 2 + (cell[1] - lat) ** 2,
                                default=None)
        if match is None and not value_raster_exists and raw_date != _cache_date:
            query = f"""
                SELECT c.long AS lon, c.lat AS lat,
                       COALESCE(d.swe, 0) AS swe,
                       COALESCE(d.snow_depth, 0) AS depth
                FROM `{self.table_prefix}.snodas_data_sandbox` AS d
                JOIN `{self.table_prefix}.snodas_cell` AS c ON c.id = d.cell_id
                WHERE d.date = @selected_date
                  AND ABS(c.long - @longitude) <= @half_lon
                  AND ABS(c.lat - @latitude) <= @half_lat
                ORDER BY POW(c.long - @longitude, 2) + POW(c.lat - @latitude, 2)
                LIMIT 1
            """
            config = bigquery.QueryJobConfig(query_parameters=[
                bigquery.ScalarQueryParameter("selected_date", "DATE", selected_date),
                bigquery.ScalarQueryParameter("longitude", "FLOAT64", lon),
                bigquery.ScalarQueryParameter("latitude", "FLOAT64", lat),
                bigquery.ScalarQueryParameter("half_lon", "FLOAT64", GRID_CELL_LON / 2),
                bigquery.ScalarQueryParameter("half_lat", "FLOAT64", GRID_CELL_LAT / 2),
            ])
            row = next(iter(self.client.query(query, job_config=config).result()), None)
            if row is not None:
                match = (row.lon, row.lat, row.swe, row.depth)
        if match is None:
            self.send_json({"error": "No snow observation at this location."}, 404)
            return
        value = match[2] if metric == "swe" else match[3]
        self.send_json({"lon": match[0], "lat": match[1], "value": value or 0},
                       cache_control="public, max-age=86400")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    default_host = "0.0.0.0" if os.getenv("PORT") else "127.0.0.1"
    parser.add_argument("--host", default=os.getenv("SNOWMAP_HOST", default_host),
                        help="Bind address (Cloud Run uses 0.0.0.0)")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    parser.add_argument("--project", default=os.getenv("SNOWMAP_GCP_PROJECT"),
                        help="Google Cloud project; otherwise uses ADC's configured project")
    parser.add_argument("--dataset", default=os.getenv("SNOWMAP_BIGQUERY_DATASET", "snowmap"))
    parser.add_argument("--raster-bucket", default=os.getenv("SNOWMAP_RASTER_BUCKET"),
                        help="Cloud Storage bucket for .snvr files; defaults to local files")
    max_billed_bytes = os.getenv("SNOWMAP_BIGQUERY_MAX_BYTES_BILLED")
    parser.add_argument("--max-billed-bytes", type=int,
                        default=int(max_billed_bytes) if max_billed_bytes else None,
                        help="Maximum BigQuery bytes billed per query (defaults to no limit locally; "
                             "set 1073741824 for a 1 GiB cap)")
    args = parser.parse_args()

    client = bigquery.Client(project=args.project) if args.project else bigquery.Client()
    if args.max_billed_bytes is not None:
        client.default_query_job_config = bigquery.QueryJobConfig(
            maximum_bytes_billed=args.max_billed_bytes
        )
    gcs_client = storage.Client(project=client.project) if args.raster_bucket else None
    handler = type("ConfiguredSnowMapHandler", (SnowMapHandler,), {
        "client": client,
        "storage_client": gcs_client,
        "table_prefix": f"{client.project}.{args.dataset}",
        "raster_bucket": args.raster_bucket,
    })
    server = ThreadingHTTPServer((args.host, args.port), handler)
    print(f"SnowMap site listening on {args.host}:{args.port}")
    print(f"BigQuery source: {client.project}.{args.dataset}")
    print(f"Value rasters: gs://{args.raster_bucket}/" if args.raster_bucket
          else "Value rasters: local filesystem")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopping SnowMap local server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
