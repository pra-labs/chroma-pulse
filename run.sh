#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [[ -f ".venv/bin/activate" ]]; then
  # shellcheck disable=SC1091
  source ".venv/bin/activate"
fi

pkill -f "uvicorn backend.main:app" 2>/dev/null || true
pkill -f "melk --daemon" 2>/dev/null || true

exec uvicorn backend.main:app --host 0.0.0.0 --port 8765
