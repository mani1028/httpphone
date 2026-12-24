#!/usr/bin/env bash
# Single entry: local test server with website IP banner and teardown.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if [[ ! -x .venv/bin/python ]]; then
  python3.12 -m venv .venv 2>/dev/null || python3 -m venv .venv
fi
exec .venv/bin/python scripts/test_lab.py "$@"