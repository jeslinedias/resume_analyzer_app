#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"
if [ ! -x ".venv/bin/python" ]; then
  echo "Error: .venv not found. Run ./start.sh or create .venv first." >&2
  exit 1
fi
".venv/bin/python" job_feed.py
