#!/usr/bin/env bash
set -euo pipefail

# Ephemeral seeded sandbox for zero-side-effect manual UAT & rapid iteration.
# - Enforces single active sandbox by default: starting a new sandbox automatically
#   stops & wipes any previously running sandbox so old instances never linger.
# - Runs the latest local backend (--reload), worker, and frontend (Vite HMR)
# - Uses an in-memory tmpfs PostgreSQL container (--rm) with production init-roles.sql
# - Uses a temporary DATA_DIR under /tmp
# - Wipes every child process, container, and temp file automatically on Ctrl-C / exit

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

TMP_BASE="${TMPDIR:-/tmp}"
TMP_BASE="${TMP_BASE%/}"
STATE_FILE="${TMP_BASE}/paperreed-sandbox.state"

SCENARIO="${SANDBOX_SCENARIO:-demo}"
SANDBOX_USER="${SANDBOX_USER:-demo}"
SANDBOX_PASS="${SANDBOX_PASS:-demo123456}"
OFFLINE_MODE=0
SYNTHETIC_ONLY=0
OPEN_BROWSER=0
DB_PORT="${SANDBOX_DB_PORT:-5433}"
API_PORT="${SANDBOX_API_PORT:-8001}"
WEB_PORT="${SANDBOX_WEB_PORT:-5174}"

usage() {
  cat <<'EOF'
Usage: ./scripts/sandbox.sh [start|stop|clean] [options]

Commands:
  start                Stop any existing sandbox, then start a fresh ephemeral sandbox (default)
  stop | clean         Stop any running sandbox and wipe all sandbox containers & temp dirs

Options (for start):
  --scenario <name>    Seed scenario: demo (default) | empty
  --offline            Disable .env external LLM/embedding/parser templates
  --synthetic-only     Generate synthetic PDFs instead of loading datasets/papers/
  --open               Open the sandbox Web UI in your default browser once ready
  --db-port <port>     PostgreSQL port (default: 5433)
  --api-port <port>    FastAPI port (default: 8001)
  --web-port <port>    Vite frontend port (default: 5174)
  -h, --help           Show this help message
EOF
}

kill_tree() {
  local pid="$1"
  local sig="${2:-TERM}"
  local child
  for child in $(pgrep -P "${pid}" 2>/dev/null || true); do
    kill_tree "${child}" "${sig}"
  done
  kill "-${sig}" "${pid}" 2>/dev/null || true
}

stop_process() {
  local pid="$1"
  if [[ -z "${pid}" ]] || [[ "${pid}" == "$$" ]] || ! kill -0 "${pid}" 2>/dev/null; then
    return
  fi
  kill_tree "${pid}" TERM
  for _ in $(seq 1 25); do
    if ! kill -0 "${pid}" 2>/dev/null; then
      break
    fi
    sleep 0.1
  done
  if kill -0 "${pid}" 2>/dev/null; then
    kill_tree "${pid}" KILL
  fi
  wait "${pid}" 2>/dev/null || true
}

stop_existing_sandboxes() {
  local quiet="${1:-0}"
  local stopped_any=0

  # 1. Stop any sandbox recorded in the state file
  if [[ -f "${STATE_FILE}" ]]; then
    local prev_sandbox_pid="" prev_api_pid="" prev_worker_pid="" prev_web_pid=""
    # shellcheck disable=SC1090
    source "${STATE_FILE}" 2>/dev/null || true
    prev_sandbox_pid="${STATE_SANDBOX_PID:-}"
    prev_api_pid="${STATE_API_PID:-}"
    prev_worker_pid="${STATE_WORKER_PID:-}"
    prev_web_pid="${STATE_WEB_PID:-}"
    for pid in "${prev_sandbox_pid}" "${prev_web_pid}" "${prev_worker_pid}" "${prev_api_pid}"; do
      if [[ -n "${pid}" ]] && [[ "${pid}" != "$$" ]] && kill -0 "${pid}" 2>/dev/null; then
        stop_process "${pid}"
        stopped_any=1
      fi
    done
    rm -f "${STATE_FILE}"
  fi

  # 2. Stop any other running scripts/sandbox.sh instances (e.g. legacy runs without state file)
  local pid
  for pid in $(pgrep -f "scripts/sandbox\.sh" 2>/dev/null || true); do
    if [[ "${pid}" != "$$" ]] && [[ "${pid}" != "${PPID}" ]]; then
      stop_process "${pid}"
      stopped_any=1
    fi
  done

  # 3. Remove any sandbox PostgreSQL containers (labeled or legacy naming)
  local containers
  containers="$(
    {
      docker ps -aq --filter "label=paperreed.sandbox=true" 2>/dev/null || true
      docker ps -aq --filter "name=paperreed-sandbox-db-" 2>/dev/null || true
    } | sort -u
  )"
  if [[ -n "${containers}" ]]; then
    # shellcheck disable=SC2086
    docker rm -f ${containers} >/dev/null 2>&1 || true
    stopped_any=1
    if [[ "${quiet}" -eq 0 ]]; then
      echo "[sandbox] Removed containers: $(echo "${containers}" | tr '\n' ' ')"
    fi
  fi

  # 4. Remove any leftover temporary sandbox data directories
  local removed_dirs=0
  shopt -s nullglob
  for dir in "${TMP_BASE}"/paperreed-sandbox.*; do
    if [[ "${dir}" != "${STATE_FILE}" ]]; then
      rm -rf "${dir}"
      removed_dirs=$((removed_dirs + 1))
      stopped_any=1
    fi
  done
  shopt -u nullglob

  if [[ "${quiet}" -eq 0 ]]; then
    if [[ "${stopped_any}" -eq 1 ]]; then
      echo "[sandbox] Stopped existing sandbox processes and removed ${removed_dirs} temp dir(s)."
    else
      echo "[sandbox] No running or stray sandbox found."
    fi
  elif [[ "${stopped_any}" -eq 1 ]]; then
    echo "[sandbox] Replaced previously running sandbox instance."
  fi
}

COMMAND="start"
if [[ $# -gt 0 ]]; then
  case "$1" in
    start|stop|clean)
      COMMAND="$1"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
  esac
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --scenario)
      SCENARIO="${2:?--scenario requires a value (demo|empty)}"
      shift 2
      ;;
    --offline)
      OFFLINE_MODE=1
      shift
      ;;
    --synthetic-only)
      SYNTHETIC_ONLY=1
      shift
      ;;
    --open)
      OPEN_BROWSER=1
      shift
      ;;
    --db-port)
      DB_PORT="${2:?--db-port requires a port}"
      shift 2
      ;;
    --api-port)
      API_PORT="${2:?--api-port requires a port}"
      shift 2
      ;;
    --web-port)
      WEB_PORT="${2:?--web-port requires a port}"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "[sandbox] Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ "${COMMAND}" == "stop" || "${COMMAND}" == "clean" ]]; then
  stop_existing_sandboxes 0
  exit 0
fi

if [[ "${SCENARIO}" != "demo" && "${SCENARIO}" != "empty" ]]; then
  echo "[sandbox] ERROR: --scenario must be 'demo' or 'empty' (got '${SCENARIO}')." >&2
  exit 2
fi

# Always stop any previously running sandbox first so old instances never linger
stop_existing_sandboxes 1

for port in "${DB_PORT}" "${API_PORT}" "${WEB_PORT}"; do
  if lsof -iTCP:"${port}" -sTCP:LISTEN -n -P >/dev/null 2>&1; then
    echo "[sandbox] ERROR: port ${port} is already in use by another process." >&2
    lsof -iTCP:"${port}" -sTCP:LISTEN -n -P >&2 || true
    exit 1
  fi
done

DB_CONTAINER="paperreed-sandbox-db-$$"
SANDBOX_DATA_DIR="$(mktemp -d "${TMP_BASE}/paperreed-sandbox.XXXXXX")"

API_PID=""
WORKER_PID=""
WEB_PID=""
CLEANED_UP=0

write_state() {
  cat >"${STATE_FILE}" <<EOF
STATE_SANDBOX_PID=$$
STATE_API_PID=${API_PID}
STATE_WORKER_PID=${WORKER_PID}
STATE_WEB_PID=${WEB_PID}
STATE_DB_CONTAINER=${DB_CONTAINER}
STATE_DATA_DIR=${SANDBOX_DATA_DIR}
EOF
}

cleanup() {
  if [[ "${CLEANED_UP}" -eq 1 ]]; then
    return
  fi
  CLEANED_UP=1
  echo ""
  echo "[sandbox] Shutting down and wiping all ephemeral state..."
  stop_process "${WEB_PID}"
  stop_process "${WORKER_PID}"
  stop_process "${API_PID}"
  docker rm -f "${DB_CONTAINER}" >/dev/null 2>&1 || true
  rm -rf "${SANDBOX_DATA_DIR}"
  if [[ -f "${STATE_FILE}" ]] && grep -q "^STATE_SANDBOX_PID=$$\$" "${STATE_FILE}" 2>/dev/null; then
    rm -f "${STATE_FILE}"
  fi
  echo "[sandbox] Cleanly removed processes, DB container (${DB_CONTAINER}), and ${SANDBOX_DATA_DIR}."
}

trap cleanup EXIT INT TERM
write_state

ADMIN_DB_PASS="$(openssl rand -hex 24)"
APP_DB_PASS="$(openssl rand -hex 24)"
MASTER_KEY="$(openssl rand -hex 24)"
SESSION_SECRET="$(openssl rand -hex 24)"

echo "[sandbox] Starting ephemeral tmpfs PostgreSQL on 127.0.0.1:${DB_PORT}..."
docker run -d --rm \
  --name "${DB_CONTAINER}" \
  --label paperreed.sandbox=true \
  --tmpfs /var/lib/postgresql/data:rw,size=512m \
  -e POSTGRES_DB=paperreed \
  -e POSTGRES_USER=postgres \
  -e "POSTGRES_PASSWORD=${ADMIN_DB_PASS}" \
  -e "PAPERREED_DB_PASSWORD=${APP_DB_PASS}" \
  -e POSTGRES_INITDB_ARGS="--encoding=UTF8 --locale=C.UTF-8" \
  -v "${ROOT_DIR}/docker/postgres/init-roles.sql:/docker-entrypoint-initdb.d/01-init-roles.sql:ro" \
  -p "127.0.0.1:${DB_PORT}:5432" \
  pgvector/pgvector:pg17 >/dev/null

DB_READY=0
for _ in $(seq 1 40); do
  if docker exec "${DB_CONTAINER}" pg_isready -U postgres -d paperreed >/dev/null 2>&1 \
    && docker exec "${DB_CONTAINER}" psql -U postgres -d paperreed -tAc \
      "SELECT 1 FROM pg_roles WHERE rolname = 'paperreed_app'" 2>/dev/null | grep -q 1; then
    DB_READY=1
    break
  fi
  sleep 0.5
done

if [[ "${DB_READY}" -ne 1 ]]; then
  echo "[sandbox] ERROR: PostgreSQL container failed to initialize. Logs:" >&2
  docker logs "${DB_CONTAINER}" >&2 || true
  exit 1
fi

export APP_ENV="development"
export COOKIE_SECURE="false"
export DATABASE_URL="postgresql+psycopg://paperreed_app@127.0.0.1:${DB_PORT}/paperreed"
export PAPERREED_DB_PASSWORD="${APP_DB_PASS}"
export DATABASE_MIGRATION_URL="postgresql+psycopg://postgres:${ADMIN_DB_PASS}@127.0.0.1:${DB_PORT}/paperreed"
export DATA_DIR="${SANDBOX_DATA_DIR}"
export APP_MASTER_KEY="${MASTER_KEY}"
export APP_SESSION_SECRET="${SESSION_SECRET}"

if [[ "${OFFLINE_MODE}" -eq 1 ]]; then
  export ALLOW_INSTANCE_MODEL_TEMPLATES="false"
  MODEL_STATUS="disabled (--offline)"
else
  MODEL_STATUS="inherited from .env (pass --offline to disable)"
fi

echo "[sandbox] Running Alembic migrations..."
uv run --directory backend alembic -c alembic.ini upgrade head >/dev/null

echo "[sandbox] Seeding scenario '${SCENARIO}'..."
SEED_ARGS=(--scenario "${SCENARIO}" --username "${SANDBOX_USER}" --password "${SANDBOX_PASS}")
if [[ "${SYNTHETIC_ONLY}" -eq 1 ]]; then
  SEED_ARGS+=(--synthetic-only)
fi
SEED_SUMMARY="$(uv run --directory backend paperreed sandbox seed "${SEED_ARGS[@]}")"
echo "[sandbox] Seed summary: ${SEED_SUMMARY}"

echo "[sandbox] Starting API (127.0.0.1:${API_PORT}, --reload), worker, and Vite (127.0.0.1:${WEB_PORT})..."
uv run --project backend uvicorn paperreed.api.app:app \
  --host 127.0.0.1 --port "${API_PORT}" --reload \
  >"${SANDBOX_DATA_DIR}/api.log" 2>&1 &
API_PID=$!

uv run --project backend python -m paperreed.worker.main \
  >"${SANDBOX_DATA_DIR}/worker.log" 2>&1 &
WORKER_PID=$!

VITE_API_TARGET="http://127.0.0.1:${API_PORT}" \
  pnpm --dir frontend dev --host 127.0.0.1 --port "${WEB_PORT}" --strictPort \
  >"${SANDBOX_DATA_DIR}/web.log" 2>&1 &
WEB_PID=$!

write_state

for _ in $(seq 1 40); do
  if curl -fsS "http://127.0.0.1:${API_PORT}/api/v1/health" >/dev/null 2>&1 \
    && curl -fsS "http://127.0.0.1:${WEB_PORT}/" >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done

if ! curl -fsS "http://127.0.0.1:${API_PORT}/api/v1/health" >/dev/null 2>&1; then
  echo "[sandbox] ERROR: API failed to start. Log:" >&2
  cat "${SANDBOX_DATA_DIR}/api.log" >&2 || true
  exit 1
fi

if ! curl -fsS "http://127.0.0.1:${WEB_PORT}/" >/dev/null 2>&1; then
  echo "[sandbox] ERROR: Frontend failed to start. Log:" >&2
  cat "${SANDBOX_DATA_DIR}/web.log" >&2 || true
  exit 1
fi

if [[ "${OPEN_BROWSER}" -eq 1 ]] && command -v open >/dev/null 2>&1; then
  open "http://127.0.0.1:${WEB_PORT}" >/dev/null 2>&1 || true
fi

cat <<EOF

====================================================================
  PaperReed Ephemeral Sandbox Ready (Zero Side-Effects)
--------------------------------------------------------------------
  Web UI   : http://127.0.0.1:${WEB_PORT}
  API Docs : http://127.0.0.1:${API_PORT}/api/docs
  Login    : ${SANDBOX_USER} / ${SANDBOX_PASS}
  Scenario : ${SCENARIO}
  Models   : ${MODEL_STATUS}
  Data Dir : ${SANDBOX_DATA_DIR} (auto-deleted on exit)
  DB       : ${DB_CONTAINER} (tmpfs @ 127.0.0.1:${DB_PORT}, auto-removed on exit)
  Logs     : ${SANDBOX_DATA_DIR}/{api,worker,web}.log
--------------------------------------------------------------------
  Code edits hot-reload automatically.
  Press Ctrl-C (or run 'mise run sandbox:stop') to stop and wipe all.
====================================================================

EOF

wait "${API_PID}" "${WORKER_PID}" "${WEB_PID}"
