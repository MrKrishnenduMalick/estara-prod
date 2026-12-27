#!/usr/bin/env bash
# Migrate, prepare the first workspace, and serve the API. Safe to run on every start.
set -euo pipefail
cd "$(dirname "$0")"
export DATASET_DIR="${DATASET_DIR:-$(cd .. && pwd)/dataset/ESTARA_DEMO_DATA}"
PY="${PYTHON:-python}"
"$PY" -m app.provision init
exec "$PY" -m uvicorn app.main:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8080}" --no-server-header
