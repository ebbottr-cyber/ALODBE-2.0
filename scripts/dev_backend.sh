#!/usr/bin/env bash
# Start the backend on port 8710 (Linux/macOS dev).
set -euo pipefail
cd "$(dirname "$0")/.."
if [ ! -d .venv ]; then python3.12 -m venv .venv; fi
.venv/bin/python -m pip install -q -e "backend[dev]"
exec .venv/bin/python -m alodbe
