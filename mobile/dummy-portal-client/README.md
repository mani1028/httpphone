# HTTPPhone API dummy (external app)

Second APK that behaves like your **external backend/Plivo replacement** in dev: it calls the same gateway REST API as the portal, without going through HTTPPhone’s SIM bridge UI.

## Install

```sh
cd mobile/dummy-portal-client
./gradlew assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

## Use

1. Start the gateway on your Mac: `./scripts/start --test-number +…` (phone and laptop on same Wi‑Fi).
2. In the portal: **Developers → API key** (Dispatch scope). Copy the secret.
3. Open **HTTPPhone API dummy** on the phone:
   - **Gateway URL:** `http://192.168.x.x:8000` (your Mac LAN IP, not `127.0.0.1`).
   - **API key:** paste dispatch key.
   - **E.164:** allowlisted test number.
4. **GET /v1/sim-bridge** — same check as the portal.
5. **POST dev voice** — queues `sim_sip` echo; the **HTTPPhone** app must be paired, gateway running, Shizuku up.

**Open portal in browser** opens the main portal for Listen live / Activity.

## Deep link (optional)

```text
httpphone-dev://gateway/check?server=http://192.168.0.233:8000
httpphone-dev://gateway/call?server=http://192.168.0.233:8000&recipient=%2B1...
```

Set API key in the app first (stored in app prefs).

## What this proves

| App | Role |
| --- | --- |
| `com.httpphone.gateway` | SIM transport + SIP bridge (`PhoneService`, `GatewayService`) |
| `com.httpphone.dummyclient` | External automation calling `POST /v1/calls` |

Real two-way SIM audio still runs only through the main HTTPPhone APK when the bridge is healthy.