#!/bin/sh
# Live SIM voice checklist (requires Docker, ADB device, paired HTTPPhone). Does not fake pass.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
SERIAL="${ANDROID_SERIAL:-}"
adb_sel() { if [ -n "$SERIAL" ]; then adb -s "$SERIAL" "$@"; else adb "$@"; fi; }

fail() { echo "BLOCKED: $*" >&2; exit 2; }

echo "=== HTTPPhone live device voice ==="
adb_sel devices | grep -v 'List of' | grep -q device || fail "No ADB device (USB or adb connect)"
docker info >/dev/null 2>&1 || fail "Start Docker Desktop, then: ./scripts/test_lab.sh up --test-number +YOUR_E164"

./scripts/test_lab.sh up --test-number "${HTTPPHONE_TEST_NUMBER:-+916302853472}" || true

APK="$ROOT/frontend/public/downloads/HTTPPhone.apk"
[ -f "$APK" ] || APK="$ROOT/mobile/android/app/build/outputs/apk/release/app-release.apk"
adb_sel install -r "$APK" || fail "APK install failed (MIUI: enable Install via USB)"

echo "On phone: pair portal, Voice on, Voice bridge setup, Start gateway."
echo "Then run: .venv/bin/python scripts/dev_voice_retest.py --place-call"
echo "Verify Listen live + physical handset silence beside phone."