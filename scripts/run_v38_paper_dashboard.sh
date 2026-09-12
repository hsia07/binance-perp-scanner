#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
HOST="${V38_DASHBOARD_HOST:-127.0.0.1}"
PORT="${V38_DASHBOARD_PORT:-8787}"

exec python3 scripts/v38_paper_dashboard.py --host "$HOST" --port "$PORT"
