#!/usr/bin/env bash
# Boots the real API (no database needed for these checks) and looks at what a stranger would see:
# every portal route refuses a request without a session, devices are refused without a token, and the
# security headers are on. Run from the repository root: bash ci/smoke.sh
set -euo pipefail
cd "$(dirname "$0")/../api"
export PYTHONPATH=../importers:../router AUTH_MODE=local SESSION_SECRET=ci-smoke-not-a-secret COOKIE_SECURE=0
port=${SMOKE_PORT:-8097}
export PUBLIC_URL="http://127.0.0.1:$port"
python -m uvicorn app:app --host 127.0.0.1 --port "$port" --log-level warning >/tmp/panopticon-smoke.log 2>&1 &
pid=$!
trap 'kill $pid 2>/dev/null || true' EXIT
for _ in $(seq 1 40); do
  curl -s -o /dev/null "http://127.0.0.1:$port/api/me" && break
  kill -0 $pid 2>/dev/null || { echo "the API did not start:"; cat /tmp/panopticon-smoke.log; exit 1; }
  sleep 0.5
done
fail=0
code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
check() { # name, expected, actual
  if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected $2, got $3"; fail=1; fi
}
base="http://127.0.0.1:$port"
for route in /api/me /api/overview /api/version /api/map /api/devices /api/sources; do
  check "$route needs a session" 401 "$(code "$base$route")"
done
check "ingest refuses a request without a token" 401 "$(code -X POST "$base/api/ingest/health")"
headers=$(curl -si "$base/api/me")
for h in 'x-content-type-options: nosniff' 'referrer-policy: no-referrer' 'x-frame-options: SAMEORIGIN'; do
  if echo "$headers" | tr -d '\r' | grep -qi "^$h$"; then echo "ok   header $h"; else echo "FAIL missing header $h"; fail=1; fi
done
exit $fail
