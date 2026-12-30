#!/usr/bin/env bash
set -euo pipefail

# Safe pull-based auto-updater for a single-host PaperReed Docker Compose deployment.
# Checks GHCR for a newer image digest, runs migrations before restarting api/worker,
# verifies /api/v1/health, and automatically rolls back to the previous local image on failure.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ -n "${PAPERREED_DEPLOY_DIR:-}" ]]; then
  DEPLOY_DIR="${PAPERREED_DEPLOY_DIR}"
elif [[ -f "${SCRIPT_DIR}/docker-compose.yml" || -f "${SCRIPT_DIR}/compose.yaml" ]]; then
  DEPLOY_DIR="${SCRIPT_DIR}"
elif [[ -f "${SCRIPT_DIR}/../docker-compose.yml" || -f "${SCRIPT_DIR}/../compose.yaml" ]]; then
  DEPLOY_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
else
  DEPLOY_DIR="${PWD}"
fi

HEALTH_URL="${PAPERREED_HEALTH_URL:-http://127.0.0.1:8000/api/v1/health}"
HEALTH_TIMEOUT="${PAPERREED_HEALTH_TIMEOUT:-45}"
LOCK_DIR="${PAPERREED_LOCK_DIR:-/tmp/paperreed-update.lock}"

log() {
  printf '[%s] [paperreed-update] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"
}

check_health() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsS --max-time 3 "${HEALTH_URL}" >/dev/null 2>&1
  elif command -v wget >/dev/null 2>&1; then
    wget -qO- --timeout=3 "${HEALTH_URL}" >/dev/null 2>&1
  else
    log "ERROR: neither curl nor wget is available for health checks"
    return 1
  fi
}

wait_healthy() {
  local deadline=$((SECONDS + HEALTH_TIMEOUT))
  while (( SECONDS < deadline )); do
    if check_health; then
      return 0
    fi
    sleep 1
  done
  return 1
}

if ! mkdir "${LOCK_DIR}" 2>/dev/null; then
  log "Another update is already running (${LOCK_DIR}); skipping."
  exit 0
fi
trap 'rmdir "${LOCK_DIR}" 2>/dev/null || true' EXIT

cd "${DEPLOY_DIR}"

IMAGE_REF="${PAPERREED_IMAGE:-$(docker compose config --images api 2>/dev/null | head -n 1 || true)}"
if [[ -z "${IMAGE_REF}" ]]; then
  IMAGE_REF="ghcr.io/ogas1024/paperreed:latest"
fi

API_CID="$(docker compose ps -q api 2>/dev/null | head -n 1 || true)"
WORKER_CID="$(docker compose ps -q worker 2>/dev/null | head -n 1 || true)"
OLD_IMAGE_ID=""
API_RUNNING="false"
WORKER_RUNNING="false"
if [[ -n "${API_CID}" ]]; then
  OLD_IMAGE_ID="$(docker inspect --format='{{.Image}}' "${API_CID}" 2>/dev/null || true)"
  API_RUNNING="$(docker inspect --format='{{.State.Running}}' "${API_CID}" 2>/dev/null || echo false)"
fi
if [[ -n "${WORKER_CID}" ]]; then
  WORKER_RUNNING="$(docker inspect --format='{{.State.Running}}' "${WORKER_CID}" 2>/dev/null || echo false)"
fi

docker compose pull --quiet api
NEW_IMAGE_ID="$(docker image inspect --format='{{.Id}}' "${IMAGE_REF}" 2>/dev/null || true)"

if [[ -n "${OLD_IMAGE_ID}" && "${OLD_IMAGE_ID}" == "${NEW_IMAGE_ID}" && "${API_RUNNING}" == "true" && "${WORKER_RUNNING}" == "true" ]]; then
  exit 0
fi

log "Updating PaperReed (${OLD_IMAGE_ID:-none} -> ${NEW_IMAGE_ID:-unknown})"
docker compose up -d --wait db

if ! docker compose run --rm --no-deps migrate; then
  log "ERROR: database migration failed; keeping existing api/worker containers."
  if [[ -n "${OLD_IMAGE_ID}" && "${OLD_IMAGE_ID}" != "${NEW_IMAGE_ID}" ]]; then
    docker tag "${OLD_IMAGE_ID}" "${IMAGE_REF}"
  fi
  exit 1
fi

docker compose up -d --no-deps api worker

if wait_healthy; then
  log "Update succeeded; ${HEALTH_URL} is healthy."
  exit 0
fi

log "ERROR: api failed health check within ${HEALTH_TIMEOUT}s. Recent container logs:"
docker compose logs --tail=40 api worker >&2 || true

if [[ -n "${OLD_IMAGE_ID}" && "${OLD_IMAGE_ID}" != "${NEW_IMAGE_ID}" ]]; then
  log "Rolling back ${IMAGE_REF} to previous image ${OLD_IMAGE_ID}..."
  docker tag "${OLD_IMAGE_ID}" "${IMAGE_REF}"
  docker compose up -d --no-deps api worker
  if wait_healthy; then
    log "Rollback succeeded; previous version is healthy again."
  else
    log "ERROR: rollback container is still unhealthy; manual inspection required."
  fi
fi

exit 1
