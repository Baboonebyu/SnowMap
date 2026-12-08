# SnowMap data pipeline

## SNOTEL backfills

Fetches active Utah SNOTEL stations and daily SWE (`WTEQ`) and snow depth (`SNWD`) for an inclusive date range. The station snapshot is written as JSON and source observations are written as one row per station, date, and element.

To backfill the same period as the documented SNODAS run, use the SNOTEL wrapper. Its defaults are inclusive dates 2025-10-01 through 2026-06-30. It considers Utah SNOTEL stations that are currently inactive too, then keeps only stations with observations during the requested window. This retains a station's available dates when its record covers only part of the period:

```bash
python scripts/backfill_snotel.py
```

Override the dates or destination as needed:

```bash
python scripts/backfill_snotel.py --start 2025-10-01 --end 2026-06-30 --project snowmap-515822 --dataset snowmap
```

The AWDB fetch and BigQuery load are rerunnable. Loading replaces only date partitions present in the fetched observations, so other dates are preserved. Use `--refresh-stations` to replace the BigQuery station metadata snapshot, or `--output` and `--metadata-output` to choose output paths.

### Daily SNOTEL update

Run `scripts/update_snotel_daily.py` once each day after AWDB has published its latest daily observations. It reads `MAX(observation_date)` from the destination daily table and fetches through yesterday, starting seven days before that maximum by default. The overlap refreshes provisional values and flags; reruns replace the same date partitions. When the table is missing or empty, it starts at `--initial-start` (default `2025-10-01`). BigQuery auth uses Application Default Credentials, and the dataset must already exist.

```bash
python scripts/update_snotel_daily.py --project snowmap-515822 --dataset snowmap
```

Example crontab entry (runs daily at 7:30 AM Mountain time; set the host timezone accordingly):

```cron
30 7 * * * cd /path/to/SnowMap && /path/to/python scripts/update_snotel_daily.py --project snowmap-515822 --dataset snowmap >> data/processed/snotel_daily_cron.log 2>&1
```

Use `--lookback-days 0` to begin exactly at the latest loaded date, or `--initial-start YYYY-MM-DD` to choose the bootstrap date. Set `--end YYYY-MM-DD` to override yesterday when running manually. If the computed start date is after the end date, the script exits without fetching.

```bash
python scripts/fetch_awdb_snotel.py --start 2026-10-01 --end 2026-10-31
```

The observations CSV contains only the date, station identifiers and location, element code, source value/unit needed for conversion, quality flags, and retrieval time. `value_mm` is populated when AWDB's stored unit is inches. A separate station metadata JSON snapshot is also written but is not loaded into BigQuery. Use `--include-inactive` to include inactive stations. The BigQuery loader accepts the two ERD elements `WTEQ` and `SNWD`; additional elements can be fetched for separate analysis but must be removed or handled separately before loading.

## BigQuery tables

Create a BigQuery dataset in advance. `schemas/snotel_station.json` and `schemas/snotel_daily.json` define the ERD's two SNOTEL tables. `snotel_station` has one row per station, keyed by `station_triplet`, with station ID, name, coordinates, and elevation. `snotel_daily` has one row per station and date, keyed by `(station_triplet, observation_date)` and partitioned by `observation_date`. Each daily row stores snow depth and SWE rounded to whole millimeters, their quality flags, and the retrieval time. It uses load jobs rather than DML: station metadata loads when the station table is empty and stays unchanged on later runs; pass `--refresh-stations` to replace it. Each run overwrites only daily date partitions present in the CSV, preserving other dates and making overlapping reruns idempotent.

SNODAS uses `snodas_cell` for grid-cell metadata and `snodas_data_sandbox` for observations. The observation table is ingestion-time partitioned. Backfill and daily updater runs check which observation dates already exist and append only missing dates, so reruns do not add duplicates. Pass `--refresh-cells` to replace the cell metadata snapshot.

Install the BigQuery client and authenticate with Application Default Credentials (for example, `gcloud auth application-default login` locally). No service-account key belongs in this repository.

```bash
python -m pip install -r requirements.txt
python scripts/load_bigquery.py snotel data/processed/snotel_daily_awdb.csv --project snowmap-515822 --dataset snowmap
python scripts/load_bigquery.py snodas data/processed/snodas_utah_20261031.csv --project YOUR_PROJECT --dataset YOUR_DATASET --table snodas_data_sandbox
```

The destination dataset must already exist. The SNOTEL loader expects the long-form AWDB CSV from `fetch_awdb_snotel.py`; its exact source headers are validated before loading. The SNODAS loader expects the extractor's eight-column CSV and creates or updates `snodas_cell` and the observation table. For rerunnable SNODAS uploads, use the backfill or daily updater; a direct loader invocation appends the CSV rows as provided.

## Local website

The local website reads observations through a small read-only API in `scripts/serve_local.py`. It serves the `web/` files and exposes `/api/dates`, `/api/data?date=YYYY-MM-DD`, `/api/raster`, and `/api/cell`; the browser never receives BigQuery credentials. The API uses Application Default Credentials and queries `snodas_data_sandbox`, `snodas_cell`, `snotel_daily`, and `snotel_station` in the configured dataset. The map receives a transparent PNG raster instead of the full grid of cell values, and requests an exact cell value only when clicked. Palette-independent daily value rasters use the `.snvr` format. Build one from a processed SNODAS CSV with `python scripts/build_value_raster.py --date YYYY-MM-DD`; when a matching file exists under `data/processed/value_rasters/`, the API uses it for raster rendering and cell lookups without querying BigQuery for grid rows. Otherwise it queries BigQuery. The server keeps raw cell rows for only the newest available date in memory. Restarting the local server clears that memory cache.

After installing the requirements and authenticating once with `gcloud auth application-default login`, run this from the project root:

```bash
python scripts/serve_local.py --project snowmap-515822 --dataset snowmap
```

Then open `http://127.0.0.1:8000/`. The server binds to localhost by default. Set `SNOWMAP_GCP_PROJECT` and `SNOWMAP_BIGQUERY_DATASET` to avoid passing those options each time. The account used by ADC needs BigQuery job creation permission on the project and read access to the four tables. The frontend still needs its separate Google Maps browser key configured in `web/config/map-config.local.js`.

### SNODAS date-range backfill

`scripts/backfill_snodas.py` downloads daily unmasked archives from the NSIDC HTTPS archive, extracts Utah cells, and appends only observation dates not already in `snodas_data_sandbox`. The table is partitioned by ingestion time. It checks dates across the requested range, so missing dates between loaded dates are filled too. The destination dataset must already exist. The project and dataset default to `snowmap-515822` and `snowmap`; override them when needed. The default boundary file is `data/raw/cb_2025_us_state_500k.zip`.

```bash
python scripts/backfill_snodas.py --start 2025-10-01 --end 2026-06-30 --workers 2
```

The date bounds are inclusive. A CSV manifest at `data/processed/snodas_backfill_manifest.csv` records loaded dates and source dates with no archive. Dates already present in BigQuery are skipped; missing dates in the requested range are downloaded and appended. Downloads and extraction run concurrently (two dates by default); BigQuery loads run sequentially. `--resume` is accepted for compatibility and does not change this behavior. Successfully loaded temporary CSVs and newly downloaded archives are removed by default; use `--keep-csv` or `--keep-archives` to retain them. Existing cached archives are reused.

The loader sets the raw table to expire 59 days after the latest successful load; regular runs refresh that expiration. Query `snowmap-515822.snowmap.snodas_data_sandbox` directly; each loaded observation date appears once.

### Daily SNODAS update

Run `scripts/update_snodas_daily.py` each morning. It checks the previous day plus the two preceding days by default, downloading and appending only dates not already in `snodas_data_sandbox`. This retries recent dates whose archives were missing while leaving loaded dates untouched.

```bash
python scripts/update_snodas_daily.py --project snowmap-515822 --dataset snowmap
```

Example crontab entry for a daily 10:00 AM Mountain run (set the host or cron timezone to Mountain time):

```cron
0 10 * * * cd /path/to/SnowMap && /path/to/python scripts/update_snodas_daily.py --project snowmap-515822 --dataset snowmap >> data/processed/snodas_daily_cron.log 2>&1
```

Set `--lookback-days 0` to load only yesterday, or increase it if source files are often delayed. The boundary ZIP must exist at `data/raw/cb_2025_us_state_500k.zip` unless `--boundary-zip` is provided. The destination table is set to expire 59 days after the last successful load to meet the current sandbox limit; the daily job refreshes that expiration.

To update values or flags for a date range, fetch that range again and load the resulting CSV. For example, to refresh February 2025:

```bash
python scripts/fetch_awdb_snotel.py --start 2025-02-01 --end 2025-02-28
python scripts/load_bigquery.py snotel data/processed/snotel_daily_awdb.csv --project snowmap-515822 --dataset snowmap
```

The loader replaces those daily date partitions, so the same command can be rerun without duplicating rows. Dates outside the requested range remain in the table.

## Data caveats

- NRCS observations may be provisional and can be revised. Keep the flags and rerun recent date ranges to refresh them.
- AWDB `dataTimeZone` is a fixed offset from GMT; the returned observation date remains the source's local daily date.
- The station metadata file is a latest-run snapshot. The SNOTEL station table carries station attributes from the observations CSV, while each daily row retains its AWDB retrieval provenance.
- This step does not download SNODAS archive files or schedule jobs. The current SNODAS extractor remains a one-archive command; its output can be loaded using the command above.
