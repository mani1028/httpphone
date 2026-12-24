#!/usr/bin/env bash
# Debug HTTPPhone on emulator with Metro (live JS). Native/voice-bridge changes still need rebuild.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SERIAL="${ANDROID_SERIAL:-emulator-5554}"
export ANDROID_SERIAL="$SERIAL"

adb -s "$SERIAL" wait-for-device
adb -s "$SERIAL" reverse tcp:8081 tcp:8081 || true

if ! curl -sf http://127.0.0.1:8081/status >/dev/null 2>&1; then
  echo "Starting Metro on :8081 (leave this terminal open)…"
  (cd "$ROOT/mobile" && npm start) &
  for _ in $(seq 1 40); do
    curl -sf http://127.0.0.1:8081/status >/dev/null 2>&1 && break
    sleep 1
  done
fi

cd "$ROOT/mobile"
if [[ ! -d node_modules ]]; then npm ci; fi
if ! npx react-native run-android --device "$SERIAL" --no-packager; then
  echo "If install failed (signature mismatch), removing release APK and retrying…"
  adb -s "$SERIAL" uninstall com.httpphone.gateway || true
  npx react-native run-android --device "$SERIAL" --no-packager
fi
echo "Metro: http://127.0.0.1:8081 — edit mobile/*.js; emulator: R R or ⌘M → Reload"
echo "Voice-bridge Kotlin changes need: cd mobile/android && ./gradlew :app:installDebug"