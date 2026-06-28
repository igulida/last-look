#!/usr/bin/env bash
# Deploy Last Look to Google Cloud Run (free tier).
#
# One-time interactive prerequisites (you do these yourself):
#   gcloud auth login                       # browser sign-in
#   gcloud config set project YOUR_PROJECT  # a project with BILLING enabled (required even for free tier)
#
# Then just run:  ./deploy_cloudrun.sh
#
# The Mistral key is read from your local env/.env via the app's own load_key(), stored in Secret
# Manager, and injected at runtime. It is never printed, never committed, never baked into the image.
set -euo pipefail

REGION="${REGION:-europe-west1}"     # close to Mistral/EU; Cloud Run free tier applies in all regions
SERVICE="${SERVICE:-last-look}"
SECRET="${SECRET:-mistral-api-key}"
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"

PROJECT="$(gcloud config get-value project 2>/dev/null || true)"
if [ -z "$PROJECT" ] || [ "$PROJECT" = "(unset)" ]; then
  echo "No active project. Run: gcloud config set project YOUR_PROJECT (it must have billing enabled)." >&2
  exit 1
fi
echo "Project: $PROJECT   Region: $REGION   Service: $SERVICE"

echo "==> Enabling APIs (run, cloudbuild, artifactregistry, secretmanager)..."
gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com secretmanager.googleapis.com

echo "==> Storing the Mistral key in Secret Manager (read locally, never printed)..."
KEY="$(PYTHONPATH=src python3 -c 'from lastlook._mistral import load_key; print(load_key() or "")')"
if [ -z "$KEY" ]; then echo "No MISTRAL_API_KEY found locally (env or .env)." >&2; exit 1; fi
if gcloud secrets describe "$SECRET" >/dev/null 2>&1; then
  printf %s "$KEY" | gcloud secrets versions add "$SECRET" --data-file=- >/dev/null
else
  printf %s "$KEY" | gcloud secrets create "$SECRET" --data-file=- --replication-policy=automatic >/dev/null
fi
unset KEY

# Let Cloud Run's runtime service account read the secret (best-effort; deploy also auto-grants).
PROJNUM="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"
gcloud secrets add-iam-policy-binding "$SECRET" \
  --member="serviceAccount:${PROJNUM}-compute@developer.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor" >/dev/null 2>&1 || true

echo "==> Deploying from source (Cloud Build builds the Dockerfile)..."
gcloud run deploy "$SERVICE" \
  --source . \
  --region "$REGION" \
  --allow-unauthenticated \
  --set-secrets "MISTRAL_API_KEY=${SECRET}:latest" \
  --memory 512Mi --cpu 1 --min-instances 0 --max-instances 2 \
  --quiet

URL="$(gcloud run services describe "$SERVICE" --region "$REGION" --format='value(status.url)')"
echo
echo "DEPLOYED: $URL"
echo "Take it down later with:  gcloud run services delete $SERVICE --region $REGION"
