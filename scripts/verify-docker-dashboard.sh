#!/usr/bin/env bash
# Smoke-test the isolated Docker operator stack end-to-end.
# Usage: scripts/verify-docker-dashboard.sh
set -euo pipefail

cd "$(dirname "$0")/.."

export AKL_ADMIN_PASS="${AKL_ADMIN_PASS:-verify-pass-123}"
export AKL_JWT_SECRET="${AKL_JWT_SECRET:-verify-jwt-secret-0123456789abcdef}"
export AKL_SESSION_SECRET="${AKL_SESSION_SECRET:-verify-session-secret-0123456789}"
DASHBOARD_PORT="${AKL_DASHBOARD_PORT:-8080}"
LISTENER_PORT="${AKL_LISTENER_PORT:-8000}"
export PUBLIC_LISTENER_URL="${PUBLIC_LISTENER_URL:-http://127.0.0.1:${LISTENER_PORT}/ingest}"
export PUBLIC_DASHBOARD_URL="${PUBLIC_DASHBOARD_URL:-http://127.0.0.1:${DASHBOARD_PORT}/api/v1/fleet}"

COMPOSE="docker compose"
if ! docker compose version >/dev/null 2>&1; then
  COMPOSE="docker-compose"
fi

COMPOSE_PROJECT="${AKL_VERIFY_PROJECT:-akl-verify}"
COOKIE_JAR="$(mktemp)"
OVERRIDE_FILE="$(mktemp)"
cat > "$OVERRIDE_FILE" <<YAML
services:
  operator:
    container_name: !override "${COMPOSE_PROJECT}-operator"
    ports: !override
      - "127.0.0.1:${DASHBOARD_PORT}:8080"
      - "127.0.0.1:${LISTENER_PORT}:8000"
YAML
COMPOSE_ARGS=(-p "$COMPOSE_PROJECT" -f docker-compose.yml -f "$OVERRIDE_FILE")
cleanup() {
  $COMPOSE "${COMPOSE_ARGS[@]}" down >/dev/null 2>&1 || true
  rm -f "$COOKIE_JAR" "$OVERRIDE_FILE"
}
trap cleanup EXIT

echo "[1/8] Building operator image..."
$COMPOSE "${COMPOSE_ARGS[@]}" build

echo "[2/8] Starting operator stack..."
$COMPOSE "${COMPOSE_ARGS[@]}" up -d

echo "[3/8] Waiting for dashboard health..."
for _ in $(seq 1 60); do
  if curl -fsS http://127.0.0.1:${DASHBOARD_PORT}/api/health >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
curl -fsS http://127.0.0.1:${DASHBOARD_PORT}/api/health >/dev/null

echo "[4/8] Logging in..."
curl -fsS -c "$COOKIE_JAR" -b "$COOKIE_JAR" -o /dev/null \
  -X POST -d "username=admin&password=${AKL_ADMIN_PASS}" \
  http://127.0.0.1:${DASHBOARD_PORT}/auth/login
CSRF="$(awk '$6 == "csrf_token" {print $7}' "$COOKIE_JAR" | tail -n1)"
if [ -z "$CSRF" ]; then
  echo "Failed to obtain CSRF cookie" >&2
  exit 1
fi
request() {
  local method="$1" url="$2" data="${3:-}"
  if [ -n "$data" ]; then
    curl -fsS -b "$COOKIE_JAR" -c "$COOKIE_JAR" -X "$method" \
      -H "Content-Type: application/json" -H "X-CSRF-Token: $CSRF" \
      -d "$data" "$url"
  else
    curl -fsS -b "$COOKIE_JAR" -c "$COOKIE_JAR" -X "$method" \
      -H "X-CSRF-Token: $CSRF" "$url"
  fi
}

echo "[5/8] Generating listener keys and starting listener..."
PUB_KEY="$(request POST http://127.0.0.1:${DASHBOARD_PORT}/api/dashboard/listener/generate-keys | python3 -c 'import json,sys; print(json.load(sys.stdin)["public_key"])')"
request POST http://127.0.0.1:${DASHBOARD_PORT}/api/dashboard/listener/start >/dev/null
for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:${LISTENER_PORT}/health >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done
curl -fsS http://127.0.0.1:${LISTENER_PORT}/health | grep -q '"status":"ok"'

echo "[6/8] Previewing payload..."
PREVIEW_BODY="$(python3 - "$PUB_KEY" <<'PY'
import json, os, sys
pub = sys.argv[1]
form = {
    "name": "verify-payload",
    "target_os": "linux",
    "listener_url": os.environ.get("PUBLIC_LISTENER_URL", "http://127.0.0.1:${LISTENER_PORT}/ingest"),
    "server_public_key": pub,
    "transport_method": "http",
    "payload_id": "verifypayload123",
    "captures": {"keyboard": {"enabled": True}, "screenshot": {"enabled": True}},
    "fleet": {"enabled": True, "agent": {"controller_url": os.environ.get("PUBLIC_DASHBOARD_URL", "http://127.0.0.1:${DASHBOARD_PORT}/api/v1/fleet")}},
}
print(json.dumps({"form": form}))
PY
)"
PREVIEW="$(request POST http://127.0.0.1:${DASHBOARD_PORT}/api/dashboard/payloads/preview "$PREVIEW_BODY")"
echo "$PREVIEW" | python3 -c 'import json,sys; d=json.load(sys.stdin); assert "payload_id: verifypayload123" in d["config_yaml"]; print("preview ok")'

echo "[7/8] Building config + script artifacts..."
BUILD_BODY="$(python3 - "$PUB_KEY" <<'PY'
import json, os, sys
pub = sys.argv[1]
form = {
    "name": "verify-payload",
    "target_os": "linux",
    "listener_url": os.environ.get("PUBLIC_LISTENER_URL", "http://127.0.0.1:${LISTENER_PORT}/ingest"),
    "server_public_key": pub,
    "transport_method": "http",
    "payload_id": "verifypayload123",
    "captures": {"keyboard": {"enabled": True}},
    "fleet": {"enabled": True, "agent": {"controller_url": os.environ.get("PUBLIC_DASHBOARD_URL", "http://127.0.0.1:${DASHBOARD_PORT}/api/v1/fleet")}},
}
print(json.dumps({"form": form, "artifacts": ["config", "script"]}))
PY
)"
JOB_ID="$(request POST http://127.0.0.1:${DASHBOARD_PORT}/api/dashboard/payloads/build "$BUILD_BODY" | python3 -c 'import json,sys; print(json.load(sys.stdin)["job_id"])')"
for _ in $(seq 1 30); do
  STATUS="$(curl -fsS -b "$COOKIE_JAR" "http://127.0.0.1:${DASHBOARD_PORT}/api/dashboard/payloads/jobs/$JOB_ID" | python3 -c 'import json,sys; print(json.load(sys.stdin)["status"])')"
  [ "$STATUS" = "done" ] && break
  [ "$STATUS" = "error" ] && { echo "build job failed" >&2; exit 1; }
  sleep 0.5
done
[ "$STATUS" = "done" ]

echo "[8/8] Downloading config artifact..."
curl -fsS -b "$COOKIE_JAR" \
  http://127.0.0.1:${DASHBOARD_PORT}/api/dashboard/payloads/verifypayload123/download/config \
  | grep -q 'payload_id: verifypayload123'

echo "Docker dashboard smoke test passed."
