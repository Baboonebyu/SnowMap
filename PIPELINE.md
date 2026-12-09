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

Run `scripts/update_snotel_daily.py` once each day after AWDB has published its latest daily observations. It reads `MAX(observation_date)` from the destination daily table and fetches through yesterday, starting seven days before that maximum by default. The overlap refreshes provisional values and flags; reruns replace the same date partitions. When the table is missing or empty, it starts at `--initial-start` (default `2025-10-01`). BigQuery auth uses Application Default Credentials, and the dataset must already exist. The scheduled SNODAS updater also runs this SNOTEL updater after SNODAS succeeds, using the same project and dataset.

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

The website reads observations through a small read-only API in `scripts/serve_local.py`. It serves `web/` and exposes `/api/dates`, `/api/data?date=YYYY-MM-DD`, `/api/raster`, and `/api/cell`; the browser never receives BigQuery credentials. The API uses Application Default Credentials and queries `snodas_data_sandbox`, `snodas_cell`, `snotel_daily`, and `snotel_station` in the configured dataset. It rejects dates that are not present in SNODAS and caches the date list and date summaries for five minutes. When `SNOWMAP_RASTER_BUCKET` is configured, `/api/dates` returns only dates with both BigQuery observations and a matching `.snvr` object, so the public calendar only offers dates that can be mapped. Summary metrics come from the value raster; the API does not scan the full SNODAS table to calculate them. Set `SNOWMAP_BIGQUERY_MAX_BYTES_BILLED` to cap BigQuery queries; Cloud Run is deployed with a 1 GiB limit, while local development has no cap unless one is configured. Public API responses use short cache lifetimes.

Palette-independent daily value rasters use the `.snvr` format. Build one from a processed SNODAS CSV with `python scripts/build_value_raster.py --date YYYY-MM-DD`. Locally, a matching file under `data/processed/value_rasters/` is used for raster rendering and cell lookups; otherwise the API queries BigQuery. In production, set `SNOWMAP_RASTER_BUCKET` to a Cloud Storage bucket. The API reads `snodas_YYYYMMDD.snvr` objects from that bucket and does not query BigQuery for grid cells when an object is missing. Missing rasters return HTTP 503 until they are generated. The server caches up to three loaded rasters in memory per instance.

For a historical set of processed files named `snodas_utah_YYYYMMDD.csv`, upload rasters with `python scripts/upload_value_rasters.py --bucket BUCKET_NAME`. The script writes an upload manifest to `data/processed/value_raster_upload_manifest.csv` and retains each source CSV for retries. To have the daily SNODAS updater create and upload rasters after successful BigQuery loads, pass `--raster-bucket BUCKET_NAME` to `scripts/update_snodas_daily.py` or set `SNODAS_RASTER_BUCKET` in its environment. The daily job checks the bucket on each run and regenerates missing rasters from source archives, so it can recover even when a prior Cloud Run Job instance's temporary CSV was lost.

If historical processed CSVs are unavailable and minimizing BigQuery value scans is the priority, use `scripts/backfill_value_rasters_from_sources.py`. By default, it skips July, August, and September. Its preview performs one date-only BigQuery query, lists which remaining rasters are missing, and makes no downloads or uploads. Add `--process` to reuse local NSIDC archives, download missing source archives, extract them locally, and upload the rasters. This does not load or query cell values in BigQuery; the date-list query has a 1 GiB billed-bytes ceiling. Results go to `data/processed/value_raster_source_manifest.csv`.

As an alternative, `scripts/backfill_value_rasters_from_bigquery.py` can create the full raster archive in one values query. Run it without `--upload` to get a dry-run estimate; the default upload ceiling is 10 GiB. Add `--upload` only if you choose the BigQuery-based backfill.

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

The date bounds are inclusive. A CSV manifest at `data/processed/snodas_backfill_manifest.csv` records loaded dates and source dates with no archive. Dates already present in BigQuery are skipped; missing dates in the requested range are downloaded and appended. If `--raster-bucket` is set, already-loaded dates missing a raster object are reprocessed from the source archive and uploaded without another BigQuery load. Downloads and extraction run concurrently (two dates by default); BigQuery loads run sequentially. `--resume` is accepted for compatibility and does not change this behavior. Successfully loaded temporary CSVs and newly downloaded archives are removed by default; use `--keep-csv` or `--keep-archives` to retain them. Existing cached archives are reused.

The loader sets the raw table to expire 59 days after the latest successful load; regular runs refresh that expiration. Query `snowmap-515822.snowmap.snodas_data_sandbox` directly; each loaded observation date appears once.

### Daily SNODAS update

Run `scripts/update_snodas_daily.py` each morning. It checks the previous day plus the two preceding days by default, downloading and appending only dates not already in `snodas_data_sandbox`. This retries recent dates whose archives were missing while leaving loaded dates untouched. After SNODAS succeeds, it runs `scripts/update_snotel_daily.py` for the same project and dataset; that updater refreshes the latest SNOTEL dates and loads them into `snotel_daily`.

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
