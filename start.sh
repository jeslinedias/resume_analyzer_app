#!/usr/bin/env bash
set -e
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
source .venv/bin/activate
pip install -r requirements.txt --quiet
echo "Starting local server on http://127.0.0.1:8000 ..."
uvicorn app:app --host 127.0.0.1 --port 8000 --reload
