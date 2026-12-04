#!/usr/bin/env bash
# =============================================================================
# Least-privilege IAM for the AI Creative Studio (idempotent - safe to re-run).
#
# Creates one service account per agent and grants only the roles it needs:
#   creative-director-sa  aiplatform.user (project), run.invoker (each specialist
#                         service only), serviceAccountTokenCreator (on itself, for
#                         signing image URLs), storage.objectViewer (images bucket)
#   brand-strategist-sa   aiplatform.user
#   copywriter-sa         aiplatform.user
#   designer-sa           aiplatform.user, storage.objectCreator (images bucket)
#   critic-sa             aiplatform.user, storage.objectViewer (images bucket)
#   project-manager-sa    aiplatform.user, secretmanager.secretAccessor (notion-api-key
#                         and the Notion database-ID secrets only)
# It also keeps the images bucket private and removes public (allUsers) access
# from specialist services deployed before this change.
#
# How to run
#   Cloud Shell:
#     bash deploy/setup_least_privilege_iam.sh [PROJECT_ID] [GCS_IMAGES_BUCKET]
#   Windows (Git Bash, with the Google Cloud SDK on PATH and `gcloud auth login` done):
#     cd workshop/starter
#     MSYS_NO_PATHCONV=1 bash deploy/setup_least_privilege_iam.sh [PROJECT_ID] [GCS_IMAGES_BUCKET]
#
#   Arguments default to GOOGLE_CLOUD_PROJECT / GCS_IMAGES_BUCKET from ./.env.
#   Optional env: CLOUD_RUN_REGION (default us-central1),
#                 LOCAL_DEV_USER=you@example.com (lets that user impersonate
#                 creative-director-sa so local `adk web` can call private services;
#                 then set A2A_INVOKER_SERVICE_ACCOUNT in .env).
#
# Order: run this script, then deploy/deploy_all_specialists.py, then
# deploy/deploy_orchestrator.py. Re-run this script after the specialists exist
# so the run.invoker bindings are applied to every service.
# =============================================================================
set -euo pipefail

read_env() { [ -f .env ] && grep -E "^$1=" .env | tail -n1 | cut -d= -f2- | sed 's/[[:space:]]*#.*$//; s/^"//; s/"$//' || true; }

PROJECT_ID="${1:-${GOOGLE_CLOUD_PROJECT:-$(read_env GOOGLE_CLOUD_PROJECT)}}"
BUCKET="${2:-${GCS_IMAGES_BUCKET:-$(read_env GCS_IMAGES_BUCKET)}}"
REGION="${CLOUD_RUN_REGION:-$(read_env CLOUD_RUN_REGION)}"
REGION="${REGION:-us-central1}"
NOTION_SECRETS=("notion-api-key" "notion-project-db-id" "notion-tasks-db-id")
SPECIALIST_SERVICES=("brand-strategist" "copywriter" "designer" "critic" "project-manager")

if [ -z "$PROJECT_ID" ]; then
  echo "Usage: $0 PROJECT_ID [GCS_IMAGES_BUCKET]" >&2
  exit 1
fi

sa_email() { echo "$1-sa@${PROJECT_ID}.iam.gserviceaccount.com"; }
CD_SA="$(sa_email creative-director)"

echo "Project: $PROJECT_ID | Region: $REGION | Bucket: ${BUCKET:-<not set>}"

echo
echo "== Enabling required APIs =="
gcloud services enable iam.googleapis.com run.googleapis.com aiplatform.googleapis.com \
  secretmanager.googleapis.com storage.googleapis.com iamcredentials.googleapis.com \
  --project="$PROJECT_ID" --quiet

echo
echo "== Service accounts =="
for agent in creative-director brand-strategist copywriter designer critic project-manager; do
  email="$(sa_email "$agent")"
  if gcloud iam service-accounts describe "$email" --project="$PROJECT_ID" >/dev/null 2>&1; then
    echo "  exists   $email"
  else
    gcloud iam service-accounts create "${agent}-sa" --project="$PROJECT_ID" \
      --display-name="AI Creative Studio - ${agent}" --quiet
    echo "  created  $email"
  fi
done

project_role() {
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:$1" --role="$2" --condition=None --quiet >/dev/null
  echo "  $2 -> $1"
}

bucket_role() {
  [ -z "$BUCKET" ] && { echo "  (skipped $2 for $1: no bucket set)"; return; }
  gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" \
    --member="serviceAccount:$1" --role="$2" --project="$PROJECT_ID" --quiet >/dev/null
  echo "  $2 on gs://$BUCKET -> $1"
}

echo
echo "== Project roles (Vertex AI only) =="
for agent in creative-director brand-strategist copywriter designer critic project-manager; do
  project_role "$(sa_email "$agent")" roles/aiplatform.user
done
# Write-only telemetry for the orchestrator (Agent Engine tracing/logging is enabled).
for role in roles/logging.logWriter roles/monitoring.metricWriter roles/cloudtrace.agent; do
  project_role "$CD_SA" "$role"
done

echo
echo "== Creative Director: sign image URLs as itself =="
gcloud iam service-accounts add-iam-policy-binding "$CD_SA" --project="$PROJECT_ID" \
  --member="serviceAccount:$CD_SA" --role=roles/iam.serviceAccountTokenCreator --quiet >/dev/null
echo "  roles/iam.serviceAccountTokenCreator on $CD_SA -> $CD_SA"
if [ -n "${LOCAL_DEV_USER:-}" ]; then
  gcloud iam service-accounts add-iam-policy-binding "$CD_SA" --project="$PROJECT_ID" \
    --member="user:$LOCAL_DEV_USER" --role=roles/iam.serviceAccountTokenCreator --quiet >/dev/null
  echo "  roles/iam.serviceAccountTokenCreator on $CD_SA -> user:$LOCAL_DEV_USER"
fi

echo
echo "== Images bucket (bucket-scoped, private) =="
bucket_role "$CD_SA" roles/storage.objectViewer
bucket_role "$(sa_email designer)" roles/storage.objectCreator
bucket_role "$(sa_email critic)" roles/storage.objectViewer
if [ -n "$BUCKET" ]; then
  for member in allUsers allAuthenticatedUsers; do
    for role in roles/storage.objectViewer roles/storage.legacyObjectReader roles/storage.legacyBucketReader; do
      gcloud storage buckets remove-iam-policy-binding "gs://$BUCKET" --member="$member" \
        --role="$role" --project="$PROJECT_ID" --quiet >/dev/null 2>&1 || true
    done
  done
  gcloud storage buckets update "gs://$BUCKET" --uniform-bucket-level-access \
    --public-access-prevention --project="$PROJECT_ID" --quiet >/dev/null
  echo "  gs://$BUCKET: uniform access on, public access prevention enforced"
fi

echo
echo "== Project Manager: Notion secrets only =="
for secret in "${NOTION_SECRETS[@]}"; do
  if gcloud secrets describe "$secret" --project="$PROJECT_ID" >/dev/null 2>&1; then
    gcloud secrets add-iam-policy-binding "$secret" --project="$PROJECT_ID" \
      --member="serviceAccount:$(sa_email project-manager)" \
      --role=roles/secretmanager.secretAccessor --quiet >/dev/null
    echo "  roles/secretmanager.secretAccessor on $secret -> $(sa_email project-manager)"
  else
    echo "  (secret $secret not created yet - deploy_all_specialists.py creates it; re-run this script after)"
  fi
done

echo
echo "== Private specialist services =="
for svc in "${SPECIALIST_SERVICES[@]}"; do
  if gcloud run services describe "$svc" --region="$REGION" --project="$PROJECT_ID" >/dev/null 2>&1; then
    gcloud run services remove-iam-policy-binding "$svc" --region="$REGION" --project="$PROJECT_ID" \
      --member=allUsers --role=roles/run.invoker --quiet >/dev/null 2>&1 || true
    gcloud run services add-iam-policy-binding "$svc" --region="$REGION" --project="$PROJECT_ID" \
      --member="serviceAccount:$CD_SA" --role=roles/run.invoker --quiet >/dev/null
    echo "  $svc: public access removed, roles/run.invoker -> $CD_SA"
  else
    echo "  ($svc not deployed yet - deploy_all_specialists.py grants run.invoker on deploy)"
  fi
done

echo
echo "Done. Specialists deploy with --no-allow-unauthenticated and their own -sa identity;"
echo "the Notion key is mounted only on project-manager via --set-secrets."
