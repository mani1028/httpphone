#!/usr/bin/env bash
# Deploy HTTPPhone at https://call.aibzr.com (ports 80 + 443 via Caddy).
#
# 1) DNS: A record  call.aibzr.com  →  VPS_IP (e.g. 95.136.187.139)
# 2) Firewall: allow TCP 22, 80, 443
# 3) Run:
#      TEST_VPS_HOST=95.136.187.139 TEST_VPS_USER=root ./scripts/deploy_call_aibzr.sh
#
# Mobile app: use https://call.aibzr.com (HTTPS — works on release builds).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export TEST_VPS_DOMAIN=call.aibzr.com
export COMPOSE_FILES="-f compose.yaml -f compose.prod.yaml -f compose.call-aibzr.yaml"
exec "${ROOT}/scripts/deploy_test_vps.sh"