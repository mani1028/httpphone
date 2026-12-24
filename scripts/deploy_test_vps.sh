#!/usr/bin/env bash
# Deploy HTTPPhone to a test VPS.
#
# Plain HTTP on :8000:
#   TEST_VPS_HOST=95.136.187.139 ./scripts/deploy_test_vps.sh
#
# HTTPS at call.aibzr.com (ports 80+443) — see scripts/deploy_call_aibzr.sh
#
# Alt public ports 9080/9443:
#   TEST_VPS_DOMAIN=call.aibzr.com USE_ALT_PORTS=1 TEST_VPS_HOST=... ./scripts/deploy_test_vps.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HOST="${TEST_VPS_HOST:?Set TEST_VPS_HOST e.g. 95.136.187.139}"
USER="${TEST_VPS_USER:-root}"
SSH_PORT="${TEST_VPS_SSH_PORT:-22}"
REMOTE="${TEST_VPS_PATH:-/opt/httpphone}"
TEST_NUMBER="${TEST_NUMBER:-}"
DOMAIN="${TEST_VPS_DOMAIN:-}"
USE_ALT_PORTS="${USE_ALT_PORTS:-0}"

SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=12 -p "${SSH_PORT}")
RSYNC_SSH="ssh -p ${SSH_PORT}"

if [[ -n "${COMPOSE_FILES:-}" ]]; then
  COMPOSE=(${COMPOSE_FILES})
elif [[ -n "${DOMAIN}" ]]; then
  COMPOSE=(-f compose.yaml -f compose.prod.yaml -f compose.call-aibzr.yaml)
  [[ "${USE_ALT_PORTS}" == "1" ]] && COMPOSE+=(-f compose.call-aibzr-altports.yaml)
else
  COMPOSE=(-f compose.yaml -f compose.test-vps.yaml)
fi

COMPOSE_STR="${COMPOSE[*]}"
TITLE="${DOMAIN:-${HOST}}"
echo "=== HTTPPhone deploy → ${USER}@${HOST}:${REMOTE} (${TITLE}) ==="

if ! ssh "${SSH_OPTS[@]}" "${USER}@${HOST}" 'echo ok' >/dev/null 2>&1; then
  echo "BLOCKED: Cannot SSH to ${USER}@${HOST} port ${SSH_PORT}." >&2
  echo "  • Start the VPS; open SSH (try TEST_VPS_SSH_PORT=2222 if needed)." >&2
  echo "  • For ${DOMAIN:-HTTPS}: open TCP 80 and 443 (or 9080/9443 with USE_ALT_PORTS=1)." >&2
  exit 1
fi

ssh "${SSH_OPTS[@]}" "${USER}@${HOST}" "mkdir -p ${REMOTE} && command -v docker >/dev/null || (curl -fsSL https://get.docker.com | sh)"

rsync -az --delete -e "${RSYNC_SSH}" \
  --exclude .venv --exclude node_modules --exclude data/local --exclude .git \
  --exclude mobile \
  "${ROOT}/" "${USER}@${HOST}:${REMOTE}/"

ADMIN_KEY="$(openssl rand -base64 32 | tr -d '/+=' | head -c 43)"

ssh "${SSH_OPTS[@]}" "${USER}@${HOST}" bash -s <<EOF
set -euo pipefail
cd ${REMOTE}
if [[ ! -s .env ]]; then
  cp .env.example .env
  sed -i '/^HTTPPHONE_DATA_KEY=$/d' .env
  python3 -c "from cryptography.fernet import Fernet; print('HTTPPHONE_DATA_KEY=' + Fernet.generate_key().decode())" >> .env
  echo "HTTPPHONE_ADMIN_KEYS={\"local\":\"${ADMIN_KEY}\"}" >> .env
  echo "HTTPPHONE_LIVE_WORKSPACE=local" >> .env
fi
grep -q '^HTTPPHONE_DOMAIN=' .env 2>/dev/null || true
if [[ -n "${DOMAIN}" ]] && ! grep -q '^HTTPPHONE_DOMAIN=' .env; then
  echo "HTTPPHONE_DOMAIN=${DOMAIN}" >> .env
fi
if [[ -n "${TEST_NUMBER}" ]] && grep -q '^HTTPPHONE_SIM_SIP_ARI_PORT=' .env 2>/dev/null && ! grep -q '^HTTPPHONE_SIM_SIP_TEST_NUMBERS=' .env 2>/dev/null; then
  echo "HTTPPHONE_SIM_SIP_TEST_NUMBERS=${TEST_NUMBER}" >> .env
fi
docker compose ${COMPOSE_STR} up -d --build
sleep 5
docker compose ${COMPOSE_STR} ps
curl -sf "http://127.0.0.1:8000/health" && echo ""
docker compose ${COMPOSE_STR} logs gateway --tail 25
docker compose ${COMPOSE_STR} logs caddy --tail 15 2>/dev/null || true
EOF

echo ""
echo "=== Use on your phone ==="
if [[ -n "${DOMAIN}" ]]; then
  if [[ "${USE_ALT_PORTS}" == "1" ]]; then
    echo "  https://${DOMAIN}:9443"
  else
    echo "  https://${DOMAIN}"
  fi
else
  echo "  http://${HOST}:8000"
fi
echo "  Portal → Phone gateway → pairing code → app Connect & start"
echo "  Setup code: ssh -p ${SSH_PORT} ${USER}@${HOST} 'docker compose -f ${REMOTE}/compose.yaml exec -T gateway cat /app/data/setup-code.txt 2>/dev/null || true'"