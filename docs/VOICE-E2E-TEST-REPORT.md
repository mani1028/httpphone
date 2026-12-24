# HTTPPhone voice — end-to-end test report (live)

**Date:** 16 December 2026 (final pass this session)  
**Gateway:** `http://192.168.50.95:8000` (test lab)  
**Allowlisted E.164:** `+916302853472`  
**Release APK:** `frontend/public/downloads/HTTPPhone.apk`  
**SHA-256:** `294f26414a53b096c6cd2038ea8b10889e37f9cfc7f13f8e2c056e876b939bdf` (~44 MB, PJSUA2 + in-app permission helper)

**Voice bridge declared working:** **NO** — no live two-way PSTN audio was independently verified in this session.

---

## Deployed server retest (`95.217.40.106`)

**Portal URL:** `https://call.95.217.40.106.sslip.io`  
**Direct HTTP:** `http://95.217.40.106:8000`  
**App path on host:** `/opt/httpphone` — `compose.yaml` + `compose.test-vps.yaml` (gateway only).

| Check | Result | Evidence (16 Dec 2026 UTC) |
| --- | --- | --- |
| HTTPS `/health` | **Pass** | `{"status":"ok"}` |
| HTTPS APK download | **Pass** | SHA-256 `294f26414a53b096c6cd2038ea8b10889e37f9cfc7f13f8e2c056e876b939bdf` (46 265 035 bytes) |
| Gateway container | **Pass** | `httpphone-gateway-1` up after fix |
| Portal HTML | **Pass** | `/` returns portal shell |
| Admin `/v1/status` | **Pass** | `workspace=local`, `handset` provider, `dev_sim_voice=false` |
| HTTPPhone Voice Engine / ARI :8088 | **Fail (not HTTPPhone Voice Engine)** | Host **nginx** on `:8088`, not ARI |
| AudioSocket :9094 / SIP :5060 | **Fail** | Not listening on VPS |
| `sim_sip` stack | **Blocked** | No HTTPPhone Voice Engine container; `capabilities.dev_sim_voice=false` |
| Phone online / bridge ready | **Blocked** | `sim_bridge_handset_ready=false` (no device this session) |
| Two-way SIM / AI / SMS-WA live | **Not verified** | Requires your Redmi + consent flows |

**Incident fixed this session:** A lone `HTTPPHONE_SIM_SIP_TEST_NUMBERS` in `.env` made `Settings.load()` reject startup (`SIM SIP needs a live workspace…`). Removed partial SIM vars; gateway recovered. Empty `.env` was repopulated from `.env.example` + new admin bootstrap (see deploy script `! -s .env` guard). **Do not** set SIM test numbers without full `HTTPPHONE_SIM_SIP_*` + HTTPPhone Voice Engine on the host.

**Operator admin key (bootstrap workspace `local`):** on the VPS only — `ssh root@95.217.40.106 'cat /root/httpphone-admin-local.key'` (rotate if shared).

**Your next step (live evidence):** Install APK from the URL above → pair portal → complete **Voice bridge setup** (in-app helper, no Shizuku manager) → reply here when **online**. Then we can run echo/SMS/WA against allowlisted `+916302853472` and attach job IDs + Listen-live proof.

### Live tests with device **testing** (16 Dec 2026, deployed server)

| Test | Result | Evidence |
| --- | --- | --- |
| Handset online | **Pass** | `GET /v1/handset` — `testing` online, channels SMS/Voice/WA |
| Outbound SMS | **Pass** | Job `f6c0ac7cb03849108bf3e2d8e0c64f72` → **delivered** to `+916302853472` |
| Handset voice (relay fallback) | **Partial** | Job `31186b0ddbca4c2083357c488841d1c9` → **ringing** (no `completed`/`failed` yet on server) |
| SIM bridge / two-way PCM | **Blocked** | `bridge_cellular_ready=false` — privileged helper not running |
| WhatsApp from portal | **Blocked** | `whatsapp_ready=false` — Accessibility off on phone |

**Code fix (needs new APK):** gateway start now re-runs voice-bridge reconnect; setup `voiceBridgeReady` matches server `cellularReady`.

---

## Pass / fail / blocked matrix

| # | Test | Result | Evidence |
| --- | --- | --- | --- |
| L1 | PJSUA2 signed release APK built | **Pass** | `assembleRelease`; SHA above |
| L2 | Quality gate (`project_guard` change) | **Pass** | CONFIGURED_CHECKS_PASSED |
| L3 | Backend unit tests (265) | **Pass** | unittest discover |
| L4 | Gateway + portal up | **Pass** | test lab pid; `/health` |
| L5 | AudioSocket :9094 | **Pass** | `dev_voice_retest` / lab card |
| L6 | Docker + HTTPPhone Voice Engine ARI :8088 | **Blocked** | Docker API socket unavailable on host after `open -a Docker` |
| L7 | ADB device visible | **Blocked** | `adb devices` empty (no install/run) |
| L8 | APK install on Redmi | **Blocked** | Depends on L7 |
| L9 | SIP REGISTER (`httpphone-sim`) | **Blocked** | Needs L6+L8+voice bridge setup |
| L10 | Outbound `sim_sip` echo call | **Blocked** | HTTPPhone Voice Engine + phone |
| L11 | Caller → agent PCM (Listen live / `/audio`) | **Not verified** | No live call |
| L12 | Agent → caller PCM (callee hears chirp/echo) | **Not verified** | No live call |
| L13 | Handset silent (room speech not on PSTN) | **Not verified** | No live call |
| L14 | `assistant` + `HTTPPHONE_VOICE_AI_KEY` | **Not verified** | No live call |
| L15 | SMS / WhatsApp regression on device | **Not verified** | No ADB |
| L16 | Shizuku **manager app** absent | **Design** | In-APK `voice-bridge-starter` + `VoicePermissionHelper` — see the in-app permission helper |

---

## Permission helper (separate Shizuku app)

| Requirement | Status |
| --- | --- |
| No Play Store Shizuku manager | **Met** — bundled `libshizuku.so` + wireless-debug pairing in HTTPPhone |
| User-authorized wireless debugging | **Met** — `VoiceBridgeSetupActivity` |
| No arbitrary shell from portal/API | **Met** — starter runs fixed script only; `VoicePermissionHelper` boundary |
| Apache-2.0 attribution | **Met** — `voice-bridge-starter/NOTICE`, setup screen text, `THIRD_PARTY_NOTICES.md` |
| Cellular PCM without shell uid | **Not claimed** — still requires shell-backed privileged service; OEM audio path varies |

**Supported alternatives without bypass:** default-dialer call control only (no guaranteed PCM); OEM system app; **not** root or fake HAL.

---

## Code changes this session (summary)

- `com.httpphone.permission.VoicePermissionHelper` — HTTPPhone IPC façade over `voice-bridge-starter`
- Setup checklist + snapshot `voiceBridgeReady`; portal strings de-emphasize external Shizuku
- `sim_bridge_handset_ready` accuracy; pull persists bridge health on fast polls
- `sim_sip` waits while phone offline (retryable registration detail)
- [scripts/live_device_voice.sh](../scripts/live_device_voice.sh) for operator live run

---

## Operator: finish live sign-off

```sh
# 1. Docker must answer: docker ps
open -a Docker   # wait until docker ps works
./scripts/test_lab.sh down && ./scripts/test_lab.sh up --test-number +916302853472

# 2. Phone on same Wi‑Fi, USB debugging (Redmi: Install via USB on)
./scripts/live_device_voice.sh

# 3. On device: Voice bridge setup (no Shizuku manager install) → Start gateway

# 4. Echo call + independent audio proof
.venv/bin/python scripts/dev_voice_retest.py --base http://192.168.50.95:8000 --place-call
# Portal Listen live OR GET /v1/calls/{id}/audio — confirm PCM both ways; handset silent test beside phone
```

Record job id, timestamps, and whether remote party heard echo chirp — attach to this report before marking **working**.