#!/usr/bin/env bash
# Start the review API and the Vite dev server. Offline extraction runs first
# when outputs/ is missing. Ctrl-C stops both.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

python -m medextract extract --all --provider offline --if-missing

python -m uvicorn medextract.api:app --host 127.0.0.1 --port 8000 &
API_PID=$!
cleanup() {
  kill "$API_PID" 2>/dev/null || true
}
trap cleanup EXIT

if [[ ! -d frontend/node_modules ]]; then
  npm --prefix frontend ci
fi
npm --prefix frontend run dev -- --host 127.0.0.1 --port 5173
