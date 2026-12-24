#!/bin/sh
set -eu
CONF="/etc/asterisk"
for f in httpphone-sim-pjsip.conf httpphone-sim-extensions.conf httpphone-http.conf httpphone-ari.conf; do
  if [ -f "/mnt/httpphone/${f}" ]; then
    cp "/mnt/httpphone/${f}" "${CONF}/${f}"
  fi
done
for mod in res_http_websocket res_ari res_ari_channels res_ari_endpoints res_pjsip chan_pjsip app_audiosocket; do
  asterisk -rx "module load ${mod}.so" 2>/dev/null || true
done
exec /usr/sbin/asterisk -f -U root -G root