#!/usr/bin/env bash
# Verify the isolated Docker CTF environment end-to-end.

set -euo pipefail

COMPOSE_FILE="docker-compose.test.yml"
AUTH_TOKEN="test-auth-token-for-ctf-development-only"
COLLECTOR_URL="http://localhost:18000"
DASHBOARD_URL="http://localhost:18080"

cleanup() {
    docker compose -f "$COMPOSE_FILE" down >/dev/null 2>&1 || true
}

wait_for_log() {
    local pattern="$1"
    local label="$2"
    local deadline=$((SECONDS + 90))

    while (( SECONDS < deadline )); do
        if docker compose -f "$COMPOSE_FILE" logs attacker-server victim-agent 2>/dev/null | grep -q "$pattern"; then
            printf 'ok: %s\n' "$label"
            return 0
        fi
        sleep 3
    done

    printf 'error: timed out waiting for %s\n' "$label" >&2
    docker compose -f "$COMPOSE_FILE" logs --tail=200 attacker-server victim-agent >&2 || true
    return 1
}

wait_for_http() {
    local label="$1"
    local url="$2"
    shift 2
    local deadline=$((SECONDS + 90))

    while (( SECONDS < deadline )); do
        if curl -fsS "$@" "$url" >/dev/null; then
            printf 'ok: %s\n' "$label"
            return 0
        fi
        sleep 3
    done

    printf 'error: timed out waiting for %s\n' "$label" >&2
    docker compose -f "$COMPOSE_FILE" logs --tail=200 attacker-server >&2 || true
    return 1
}

trap cleanup EXIT

if ! docker info >/dev/null 2>&1; then
    printf 'error: Docker daemon is not running\n' >&2
    exit 1
fi

printf '==> Preparing Docker test configuration\n'
cleanup
./test-setup.sh docker

printf '==> Starting isolated CTF stack\n'
docker compose -f "$COMPOSE_FILE" up -d --build

printf '==> Checking host collector health\n'
wait_for_http 'collector health' "$COLLECTOR_URL/health" -H "Authorization: Bearer $AUTH_TOKEN"

printf '==> Checking host dashboard login\n'
wait_for_http 'dashboard login' "$DASHBOARD_URL/login"

printf '==> Checking runtime flow\n'
wait_for_log 'POST /api/v1/fleet/register HTTP/1.1" 200 OK' 'fleet registration'
wait_for_log 'POST /api/v1/fleet/heartbeat HTTP/1.1" 200 OK' 'fleet heartbeat'
wait_for_log 'POST /ingest HTTP/1.1" 200 OK' 'encrypted ingest'

printf '==> Running Docker simulator tests\n'
docker compose -f "$COMPOSE_FILE" --profile testing run --rm --build test-simulator

printf '==> Docker CTF verification passed\n'
