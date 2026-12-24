#!/usr/bin/env bash
# Minimal automated two-way SIM stack (LAN): Docker HTTPPhone Voice Engine + gateway + optional Echo call.
#
#   TEST_NUMBER=+916302853472 ./scripts/two_way.sh up
#   ./scripts/two_way.sh status
#   ./scripts/two_way.sh call
#   ./scripts/two_way.sh down
#
# Phone (one-time): same Wi‑Fi → open printed URL → pair → Voice on → Start gateway →
# complete voice bridge pairing in Call connection settings.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${ROOT}/.venv/bin/python"
cd "$ROOT"

usage() {
  cat <<'EOF'
HTTPPhone two-way SIM (small automated setup)

  TEST_NUMBER=+91XXXXXXXXXX ./scripts/two_way.sh up
      Starts HTTPPhone Voice Engine (Docker) + gateway on your LAN IP. Saves secrets in data/local/.

  ./scripts/two_way.sh status
      Preflight: Docker, ARI, sim bridge capability, phone readiness hints.

  ./scripts/two_way.sh call
      Record consent (API) + queue one sim_sip Echo call to your test number.

  ./scripts/two_way.sh down
      Stop gateway and HTTPPhone Voice Engine on this machine.

Docs: docs/TWO-WAY-QUICKSTART.md
EOF
}

ensure_python() {
  if [[ ! -x "$PY" ]]; then
    python3.12 -m venv .venv 2>/dev/null || python3 -m venv .venv
  fi
}

cmd_up() {
  local tn="${TEST_NUMBER:-}"
  if [[ -z "$tn" && $# -gt 0 && "$1" == +* ]]; then
    tn="$1"
    shift
  fi
  if [[ -z "$tn" ]]; then
    echo "Set TEST_NUMBER=+E.164 (consenting number you will ring)." >&2
    echo "Example: TEST_NUMBER=+916302853472 ./scripts/two_way.sh up" >&2
    exit 1
  fi
  ensure_python
  "$PY" scripts/test_lab.py up --test-number "$tn" "$@"
  local host
  host="$("$PY" -c "import json; from pathlib import Path; p=Path('data/local/test-lab.json'); print(json.loads(p.read_text())['lan_ip'] if p.exists() else '')" 2>/dev/null || true)"
  if [[ -z "$host" ]]; then
    host="$( "$PY" -c "import sys; sys.path.insert(0,'scripts'); import local_stack; print(local_stack.detect_lan_ip() or '127.0.0.1')" )"
  fi
  cat <<EOF

=== Two-way SIM — what you do on the phone (once) ===
  1. Install HTTPPhone APK (build locally or use portal download when deployed).
  2. Open http://${host}:8000 on the same Wi‑Fi.
  3. Pair → enable Voice in portal Phones → Start gateway in the app.
  4. Settings → Call connection → finish voice bridge / wireless debugging pairing.

=== Then on this computer ===
  ./scripts/two_way.sh status
  ./scripts/two_way.sh call

EOF
}

cmd="${1:-}"
shift || true
case "${cmd:-help}" in
  up) cmd_up "$@" ;;
  status|check)
    ensure_python
    exec "$PY" scripts/dev_voice_retest.py "$@"
    ;;
  call|echo)
    ensure_python
    exec "$PY" scripts/dev_voice_retest.py --place-call "$@"
    ;;
  down|stop)
    ensure_python
    exec "$PY" scripts/test_lab.py down
    ;;
  help|-h|--help|"") usage ;;
  *)
    echo "Unknown command: $cmd" >&2
    usage >&2
    exit 1
    ;;
esac