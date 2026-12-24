#!/bin/sh
# Copy rendered HTTPPhone voice engine config and wire them into the stock image layout.
set -eu
SRC=/mnt/httpphone
CONF=/etc/asterisk

for f in httpphone-sim-pjsip.conf httpphone-sim-extensions.conf httpphone-http.conf httpphone-ari.conf; do
  cp "${SRC}/${f}" "${CONF}/${f}"
done

include_once() {
  target="$1"
  snippet="$2"
  line="#include ${snippet}"
  if ! grep -Fq "${line}" "${target}" 2>/dev/null; then
    printf '\n%s\n' "${line}" >> "${target}"
  fi
}

touch "${CONF}/pjsip.conf" "${CONF}/extensions.conf"
include_once "${CONF}/pjsip.conf" "httpphone-sim-pjsip.conf"
include_once "${CONF}/extensions.conf" "httpphone-sim-extensions.conf"
# The stock http/ari files define [general] already; replace them so HTTPPhone settings are not shadowed.
cp "${CONF}/httpphone-http.conf" "${CONF}/http.conf"
cp "${CONF}/httpphone-ari.conf" "${CONF}/ari.conf"

for mod in res_http_websocket res_ari res_ari_channels res_ari_endpoints res_pjsip chan_pjsip app_audiosocket; do
  asterisk -rx "module load ${mod}.so" 2>/dev/null || true
done

exec /usr/sbin/asterisk -f -U root -G root