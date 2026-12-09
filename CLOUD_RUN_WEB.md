# Host SnowMap on Cloud Run

This guide deploys the website and read-only API together as one public Cloud Run service. The runtime service account reads the BigQuery dataset and private raster bucket. The SNODAS update job uploads newly generated rasters to the same bucket.

The web service starts with zero minimum instances, a maximum of two instances, and a 1 GiB BigQuery bytes-billed limit per query. These settings limit usage; they are not a hard project spending cap. Cloud Run notes that a maximum-instance limit can be exceeded briefly during some traffic events. Keep the existing billing budget alerts and review Cloud Run, BigQuery, Storage, and Maps usage after launch.

## 1. Set deployment values

Run these commands from Git Bash in the project root. Choose a globally unique raster bucket name; do not make the bucket public.

```bash
export GCLOUD_PROJECT_ID="snowmap-515822"
export CLOUD_RUN_REGION="us-west3"
export RASTER_BUCKET="REPLACE_WITH_A_GLOBALLY_UNIQUE_BUCKET_NAME"
export WEB_SERVICE_NAME="snowmap-web"
export WEB_SERVICE_ACCOUNT="snowmap-web"
export WEB_SERVICE_ACCOUNT_EMAIL="${WEB_SERVICE_ACCOUNT}@${GCLOUD_PROJECT_ID}.iam.gserviceaccount.com"
export WEB_IMAGE_URI="${CLOUD_RUN_REGION}-docker.pkg.dev/${GCLOUD_PROJECT_ID}/snowmap/snowmap-web:latest"
export JOB_IMAGE_URI="${CLOUD_RUN_REGION}-docker.pkg.dev/${GCLOUD_PROJECT_ID}/snowmap/snodas-daily:latest"

gcloud config set project "$GCLOUD_PROJECT_ID"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com bigquery.googleapis.com storage.googleapis.com
gcloud storage buckets create "gs://${RASTER_BUCKET}" \
  --location="$CLOUD_RUN_REGION" --uniform-bucket-level-access
```

The existing `snowmap` Artifact Registry repository and BigQuery dataset are in project `snowmap-515822`; the dataset location is `US`.

## 2. Upload the sample rasters

Make sure the processed CSVs for the selected October 31 and February 18 dates are available with names like `snodas_utah_YYYYMMDD.csv`. The uploader defaults to `data/processed/snodas/`; for CSVs directly under `data/processed/`, pass `--processed-dir data/processed`. To upload just the two root-level sample files, run:

```bash
python scripts/upload_value_rasters.py --bucket "$RASTER_BUCKET" \
  --processed-dir data/processed \
  --date 2026-10-31 --date 2026-02-18
```

Change either year if the selected sample dates use a different year. The script keeps the CSVs and records outcomes in `data/processed/value_raster_upload_manifest.csv`. Omit both `--date` flags to upload every processed SNODAS CSV in the directory.

After the sample dates work, the rest of the archive can be generated from the NSIDC sources locally. By default, the backfill skips July, August, and September. First preview how many other dates need rasters; this performs one date-only BigQuery query but does not download or upload data:

```bash
python scripts/backfill_value_rasters_from_sources.py \
  --bucket "$RASTER_BUCKET"
```

To process missing dates, reuse local raw archives, download missing NSIDC archives, extract them locally, and upload the resulting rasters, add `--process`:

```bash
python scripts/backfill_value_rasters_from_sources.py \
  --bucket "$RASTER_BUCKET" --process
```

This source-based backfill does not query or load SNODAS cell values in BigQuery. It needs the local boundary ZIP at `data/raw/cb_2025_us_state_500k.zip`; it records missing source archives and failures in `data/processed/value_raster_source_manifest.csv`.

## 3. Create the web service identity

```bash
gcloud iam service-accounts create "$WEB_SERVICE_ACCOUNT" \
  --display-name="SnowMap public web service"

gcloud projects add-iam-policy-binding "$GCLOUD_PROJECT_ID" \
  --member="serviceAccount:${WEB_SERVICE_ACCOUNT_EMAIL}" \
  --role="roles/bigquery.jobUser"

bq query --project_id="$GCLOUD_PROJECT_ID" --location=US --use_legacy_sql=false \
  'GRANT `roles/bigquery.dataViewer` ON SCHEMA `snowmap-515822`.snowmap TO "serviceAccount:snowmap-web@snowmap-515822.iam.gserviceaccount.com"'

gcloud storage buckets add-iam-policy-binding "gs://${RASTER_BUCKET}" \
  --member="serviceAccount:${WEB_SERVICE_ACCOUNT_EMAIL}" \
  --role="roles/storage.objectViewer"
```

The web identity only needs read access to the raster bucket and BigQuery data. The daily SNODAS job uses its existing `snowmap-snodas-runner` identity. Grant that identity `roles/storage.objectUser` on the raster bucket so it can upload and retry raster objects:

```bash
export SNODAS_SERVICE_ACCOUNT_EMAIL="snowmap-snodas-runner@${GCLOUD_PROJECT_ID}.iam.gserviceaccount.com"
gcloud storage buckets add-iam-policy-binding "gs://${RASTER_BUCKET}" \
  --member="serviceAccount:${SNODAS_SERVICE_ACCOUNT_EMAIL}" \
  --role="roles/storage.objectUser"
```

`roles/storage.objectUser` permits object creation, reading, updating, and deletion. The web service itself gets only `roles/storage.objectViewer`.

## 4. Build and deploy the web service privately

```bash
gcloud builds submit --config cloudbuild-web.yaml \
  --substitutions="_IMAGE_URI=${WEB_IMAGE_URI}" .

gcloud run deploy "$WEB_SERVICE_NAME" \
  --image="$WEB_IMAGE_URI" \
  --region="$CLOUD_RUN_REGION" \
  --service-account="$WEB_SERVICE_ACCOUNT_EMAIL" \
  --no-allow-unauthenticated \
  --min=0 --max=2 --concurrency=40 \
  --cpu=1 --memory=512Mi --timeout=60 \
  --set-env-vars="SNOWMAP_GCP_PROJECT=${GCLOUD_PROJECT_ID},SNOWMAP_BIGQUERY_DATASET=snowmap,SNOWMAP_RASTER_BUCKET=${RASTER_BUCKET},SNOWMAP_BIGQUERY_MAX_BYTES_BILLED=1073741824"

gcloud run services describe "$WEB_SERVICE_NAME" \
  --region="$CLOUD_RUN_REGION" --format='value(status.url)'
```

## 5. Configure the Maps demo key, then allow public access

The map key is browser-visible by design. Do not commit it. In Google Cloud Console, set the Cloud Run service environment variable `SNOWMAP_GOOGLE_MAPS_API_KEY` to your demo key. Restrict the key to the service URL shown above if the demo key setup supports website restrictions. The app reads that environment variable and serves it to the browser through `/config/map-config.local.js`.

After the map works for you, make the service public:

```bash
gcloud run services add-iam-policy-binding "$WEB_SERVICE_NAME" \
  --region="$CLOUD_RUN_REGION" \
  --member="allUsers" --role="roles/run.invoker"
```

If project policy blocks public invocations, ask the project administrator to allow public Cloud Run access. The service has no login, so this step makes both the site and its API publicly callable.

## 6. Enable raster uploads in the daily job

The existing SNODAS job image needs rebuilding to include the raster pipeline changes, then update the job's raster-bucket environment variable:

```bash
gcloud builds submit --tag "$JOB_IMAGE_URI" .
gcloud run jobs update snodas-daily \
  --region="$CLOUD_RUN_REGION" \
  --image="$JOB_IMAGE_URI" \
  --update-env-vars="SNODAS_RASTER_BUCKET=${RASTER_BUCKET}"
```

On each successful new BigQuery load, the job builds and uploads that date's `.snvr`. If a raster is missing for a recent date that is already loaded in BigQuery, a later job run regenerates it from the source archive without loading duplicate BigQuery rows. A failed upload is recorded in the backfill manifest for logs; Cloud Run Job filesystems are temporary, so the next run checks the bucket and rebuilds a missing raster rather than relying on a CSV surviving between executions.

## 7. Check the deployment

- Open the Cloud Run URL and confirm the map, calendar, metrics, palettes, and click values work for both sample dates.
- Check Cloud Run logs for requests returning `503`; that means a valid BigQuery date still needs a raster object.
- Review the backfill and raster upload manifests for failed dates.
- Review Cloud Run instance counts and request volume, BigQuery bytes billed, Storage usage, and Google Maps usage. Budget alerts notify you but do not stop spending.

For local development, the server continues to use `127.0.0.1:8000`, local raster files, and the ignored `web/config/map-config.local.js` file. In Cloud Run, it binds to the assigned `PORT` and uses the configured bucket and environment variable.
