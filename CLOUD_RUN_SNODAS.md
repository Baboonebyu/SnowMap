# Run the daily SNODAS updater on Google Cloud

This packages `scripts/update_snodas_daily.py` as a Cloud Run Job and schedules it with Cloud Scheduler. The job downloads the Utah boundary ZIP from a private Cloud Storage bucket each run. Cloud Run logs the script output to Cloud Logging.

Before provisioning, the Google Cloud project must have a billing account linked. Cloud Run, Cloud Build, Artifact Registry, and Cloud Scheduler API activation is blocked until billing is enabled.

## Current setup status

- Project: `snowmap-515822`; BigQuery dataset location: `US` multi-region.
- Cloud Run, Cloud Storage, Cloud Scheduler, and Artifact Registry region: `us-west3` (Salt Lake City).
- Boundary bucket: `gs://snowmap-515822-snodas-boundary-20261203-7140`.
- Image: `us-west3-docker.pkg.dev/snowmap-515822/snowmap/snodas-daily:latest`.
- Cloud Run Job: `snodas-daily` is deployed.
- Initial Cloud Run execution succeeded.
- Scheduler trigger: `snodas-daily-schedule` is active at 10:00 AM Mountain time; its next scheduled time is December 4, 2026.
- The selected $5/year project budget is alerts-only. No Cloud Run spend cap is configured.

## 1. Choose a region and store the boundary file

Use the same region as the BigQuery dataset where possible. Set these values in Git Bash, replacing the bucket name with a globally unique name:

```bash
export GCLOUD_PROJECT_ID="snowmap-515822"
export CLOUD_RUN_REGION="us-west3"
export SCHEDULER_REGION="$CLOUD_RUN_REGION"
export SNODAS_BUCKET="REPLACE_WITH_A_GLOBALLY_UNIQUE_BUCKET_NAME"
export IMAGE_REPOSITORY="snowmap"
export IMAGE_NAME="snodas-daily"
export JOB_NAME="snodas-daily"
export RUNTIME_SERVICE_ACCOUNT="snowmap-snodas-runner"
export SCHEDULER_SERVICE_ACCOUNT="snowmap-snodas-scheduler"
```

Confirm the BigQuery dataset location before choosing the region. Then enable the required APIs and create a bucket in the selected region:

```bash
gcloud config set project "$GCLOUD_PROJECT_ID"
gcloud services enable run.googleapis.com cloudscheduler.googleapis.com \
  artifactregistry.googleapis.com cloudbuild.googleapis.com \
  bigquery.googleapis.com storage.googleapis.com
gcloud storage buckets create "gs://$SNODAS_BUCKET" --location="$CLOUD_RUN_REGION"
gcloud storage cp data/raw/cb_2025_us_state_500k.zip \
  "gs://$SNODAS_BUCKET/cb_2025_us_state_500k.zip"
```

## 2. Create service accounts and grant access

The Cloud Run identity needs to load/query BigQuery data and read the boundary object. Grant the BigQuery roles at the narrowest useful scope: `roles/bigquery.jobUser` on the project and `roles/bigquery.dataEditor` on the `snowmap` dataset. Grant `roles/storage.objectViewer` on the boundary bucket.

```bash
gcloud iam service-accounts create "$RUNTIME_SERVICE_ACCOUNT" \
  --display-name="SnowMap SNODAS Cloud Run job"
gcloud iam service-accounts create "$SCHEDULER_SERVICE_ACCOUNT" \
  --display-name="SnowMap SNODAS Cloud Scheduler"

export RUNTIME_SERVICE_ACCOUNT_EMAIL="${RUNTIME_SERVICE_ACCOUNT}@${GCLOUD_PROJECT_ID}.iam.gserviceaccount.com"
export SCHEDULER_SERVICE_ACCOUNT_EMAIL="${SCHEDULER_SERVICE_ACCOUNT}@${GCLOUD_PROJECT_ID}.iam.gserviceaccount.com"

gcloud projects add-iam-policy-binding "$GCLOUD_PROJECT_ID" \
  --member="serviceAccount:$RUNTIME_SERVICE_ACCOUNT_EMAIL" \
  --role="roles/bigquery.jobUser"
bq query --project_id="$GCLOUD_PROJECT_ID" --location=US --use_legacy_sql=false \
  'GRANT `roles/bigquery.dataEditor` ON SCHEMA `snowmap-515822`.snowmap TO "serviceAccount:snowmap-snodas-runner@snowmap-515822.iam.gserviceaccount.com"'
gcloud storage buckets add-iam-policy-binding "gs://$SNODAS_BUCKET" \
  --member="serviceAccount:$RUNTIME_SERVICE_ACCOUNT_EMAIL" \
  --role="roles/storage.objectViewer"
```

The person deploying the job also needs permission to attach the runtime service account. Scheduler will use its own identity to invoke the job.

## 3. Build and deploy the job

```bash
gcloud artifacts repositories create "$IMAGE_REPOSITORY" \
  --repository-format=docker \
  --location="$CLOUD_RUN_REGION" \
  --description="SnowMap pipeline images"

export IMAGE_URI="${CLOUD_RUN_REGION}-docker.pkg.dev/${GCLOUD_PROJECT_ID}/${IMAGE_REPOSITORY}/${IMAGE_NAME}:latest"
gcloud builds submit --tag "$IMAGE_URI" .

gcloud run jobs deploy "$JOB_NAME" \
  --image="$IMAGE_URI" \
  --region="$CLOUD_RUN_REGION" \
  --service-account="$RUNTIME_SERVICE_ACCOUNT_EMAIL" \
  --set-env-vars="SNODAS_BOUNDARY_GCS_URI=gs://${SNODAS_BUCKET}/cb_2025_us_state_500k.zip,SNODAS_BQ_PROJECT=${GCLOUD_PROJECT_ID},SNODAS_BQ_DATASET=snowmap,SNODAS_BQ_TABLE=snodas_data_sandbox" \
  --tasks=1 \
  --max-retries=1 \
  --task-timeout=2h \
  --cpu=1 \
  --memory=2Gi
```

Run it once manually and inspect its execution and logs before adding the schedule:

```bash
gcloud run jobs execute "$JOB_NAME" --region="$CLOUD_RUN_REGION" --wait
```

## 4. Budget alerts and manual runs

Use the existing $5/year budget as an alerts-only budget for project `snowmap-515822`. If it is not scoped to this project, add a project-scoped budget in **Billing → Budgets & alerts**. Alerts notify you when costs reach configured thresholds; they do not pause Cloud Run or cap BigQuery and storage charges.

To start a manual execution at any time:

```bash
gcloud run jobs execute snodas-daily --project=snowmap-515822 --region=us-west3 --wait
```

The `snodas-daily-schedule` trigger is already active.

## 5. Check operations and cost

- Confirm each Cloud Scheduler execution starts a Cloud Run Job and that the task exits successfully.
- Review Cloud Run task logs in Cloud Logging. The updater removes downloaded archives and temporary CSVs after successful processing; BigQuery remains the source of truth for already-loaded dates.
- Set a budget alert in Cloud Billing. Free-tier quotas are shared with other usage on the billing account, and storage, networking, logging, or BigQuery use may exceed free allowances.
