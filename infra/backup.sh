#!/usr/bin/env bash
# Nightly Postgres backup: pg_dump (inside the postgres container) | gzip ->
# gs://$BACKUP_BUCKET/backups/postgres/<UTC date>.sql.gz. Run by root cron at
# 03:00 UTC; the bucket lifecycle rule deletes dumps after 30 days.
set -euo pipefail

# cron runs with a minimal PATH; gcloud is a snap on GCE Ubuntu images.
PATH="$PATH:/usr/local/bin:/usr/bin:/bin:/snap/bin"

COMPOSE_DIR="${COMPOSE_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"

# Read only the BACKUP_BUCKET line; never source .env (it holds secrets).
bucket="${BACKUP_BUCKET:-}"
if [[ -z $bucket && -f $COMPOSE_DIR/.env ]]; then
  bucket=$(sed -n 's/^BACKUP_BUCKET=//p' "$COMPOSE_DIR/.env" | tail -n 1 | tr -d "\"'\r")
fi
if [[ -z $bucket ]]; then
  echo "backup.sh: BACKUP_BUCKET is not set (env or $COMPOSE_DIR/.env)" >&2
  exit 1
fi

tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT

cd "$COMPOSE_DIR"
# Single quotes on purpose: the variables expand inside the container, so the
# DB credentials never reach this script.
# shellcheck disable=SC2016
docker compose exec -T postgres sh -c 'pg_dump -U "${POSTGRES_USER:-postgres}" "${POSTGRES_DB:-${POSTGRES_USER:-postgres}}"' |
  gzip >"$tmp"

gzip -t "$tmp"
if [[ ! -s $tmp ]]; then
  echo "backup.sh: dump file is empty, not uploading" >&2
  exit 1
fi

url="gs://$bucket/backups/postgres/$(date -u +%Y-%m-%d).sql.gz"
gcloud storage cp --quiet "$tmp" "$url"
echo "backup.sh: uploaded $url"
