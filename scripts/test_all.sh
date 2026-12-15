#!/usr/bin/env bash
# Run every automated check: backend lint + tests, frontend typecheck + tests + build.
set -euo pipefail
cd "$(dirname "$0")/.."
.venv/bin/ruff check backend
.venv/bin/ruff format --check backend
(cd backend && ../.venv/bin/python -m pytest)
(cd frontend && npm run typecheck && npm test && npm run build)
