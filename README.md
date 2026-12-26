# HTTPPhone

**Run HTTPPhone on your own computer — no VPS needed.** HTTPPhone is a self-hosted gateway that turns your own Android phone into an SMS, two-way voice and WhatsApp gateway for local testing, controlled with `curl`, a small HTTP API, or the optional local web dashboard. Run `./httpphone up` on your Mac or Linux laptop, install the lean Android app, pair it once, and send SMS, place calls with **built-in two-way SIP voice**, and queue WhatsApp messages. There is no VPS, cloud billing or SaaS account, and no per-message or per-minute cloud cost while you develop.

**Download the Android app:** [Official Download on PhonePe Appstore](https://www.phonepeappstore.com/apps/productivity/httpphone/com.httpphone.gateway?page=details&id=com.httpphone.gateway) · direct 9.3 MB APK: `frontend/public/downloads/HTTPPhone.apk` in this repo, or `/downloads/HTTPPhone.apk` on your local gateway.

[Developer contract](docs/DEVELOPER.md) · [SIP dialer guide](docs/BUILTIN-SIP-DIALER.md) · [Architecture](docs/MASTER-ARCHITECTURE-AND-FLOW-PLAN.md) · [Deploy and secure](docs/DEPLOYMENT.md) · [Physical phone](docs/PHYSICAL-PHONE.md) · [Test lab](docs/TEST-LAB.md)

## Highlights

- **One universal ~9.3 MB APK for everyone** — `HTTPPhone.apk` is the exact same app for every user, with no custom rebuild per server. A minified, resource-shrunk `arm64-v8a` release build.
- **Run on your own computer — no VPS needed** — `./httpphone up` starts the local gateway, the optional web dashboard and the Voice Engine on your Mac or Linux laptop. The dashboard opens straight into the workspace with no login. *(Optional: deploy on a VPS later if you want 24/7 internet access.)*
- **Point the app at your computer** — open the universal app, enter your computer's local URL (for example `http://<your-ip>:8000`) and the pairing code, and use SMS, built-in 2-way SIP voice calls and WhatsApp through `curl` / the HTTP API or the optional local dashboard.
- **No wireless debugging, Shizuku or root** — SMS, handset dialing and two-way SIP audio use standard Android permissions (only Microphone for SIP audio), so pairing survives reboots and network changes.
- **Built-in 2-way SIP dialer** — the app's own Kotlin SIP dialer carries real two-way voice audio between API calls and the phone, using the standard microphone and earpiece/speaker.
- **Developer friendly** — REST endpoints, scoped API keys, signed webhooks and copy-paste `curl` examples.

## Channel capabilities

| Channel | How it runs | Phone setup | API |
| --- | --- | --- | --- |
| **SMS** | Background, automatic. Sends and receives through the phone's SIM. | SMS permissions only | `POST /v1/messages` |
| **2-way SIP voice** | Background, automatic. The built-in dialer carries audio both ways between the call and the phone. | Microphone permission only | `POST /v1/calls` with `"provider":"sim_sip"` |
| **WhatsApp** | On-phone. The app opens WhatsApp and taps Send through Android Accessibility; "sent" means Send was pressed (no delivery or read receipt). | Enable HTTPPhone in Accessibility; keep the phone awake and unlocked | `POST /api/v1/whatsapp/send` |

SMS and two-way SIP calls run silently in the background. WhatsApp from the portal is currently sent on the phone itself. Optional server-side WhatsApp: [SERVER-WHATSAPP.md](docs/SERVER-WHATSAPP.md).

## How HTTPPhone works (local testing, no VPS)

```text
 Your App / API  ──HTTP──▶  Local Gateway  ──▶  Android Phone
 (curl / REST, or the       (your computer:         (SMS · 2-way SIP voice · WhatsApp)
  optional dashboard)        queue, logs, webhooks) ◀──  status, incoming SMS, call audio
```

1. **Run locally on your computer (`./httpphone up`).** Clone the repo on your Mac or Linux laptop, on the same Wi-Fi as your phone. It starts the local gateway, the API and the HTTPPhone Voice Engine, and prints your computer's LAN URL. No VPS, no cloud billing, no SaaS account.
2. **Download the universal 9.3 MB `HTTPPhone.apk`.** It is the same APK for everyone. Get the [Official Download on PhonePe Appstore](https://www.phonepeappstore.com/apps/productivity/httpphone/com.httpphone.gateway?page=details&id=com.httpphone.gateway), the direct APK from this repo (`frontend/public/downloads/HTTPPhone.apk`), or your local gateway's `/downloads/HTTPPhone.apk` (or run `./httpphone phone` with the phone on USB). No wireless debugging, no Shizuku, no root.
3. **Enter your computer's LAN URL & pairing code in the app.** In the app, enter your computer's local URL (for example `http://<your-ip>:8000`) and the 8-digit pairing code from `./httpphone pair`. Then start testing SMS, built-in 2-way SIP voice calls and WhatsApp right away via `curl` / the REST API, or the optional local web dashboard, with live delivery logs in **Activity** and optional signed webhooks.

**Do you need the web portal?** No — it is completely optional. It is just a local testing dashboard (`http://<your-ip>:8000`) to click Send, pair phones and view logs without memorizing `curl` commands. *Optional: deploy on a VPS later if you want 24/7 internet access.*

### Local access without a login

`./httpphone up` starts the gateway in **local-open mode** (`HTTPPHONE_LOCAL_OPEN=1`), so opening `http://<LAN_IP>:8000/` on your own machine or Wi-Fi goes straight into the portal workspace — there is no login wall. Requests that a browser marks as coming from another website are still refused. Start with `HTTPPHONE_LOCAL_OPEN=0 ./httpphone up` to require the normal sign-in, and leave local-open mode off (the default) on a public server: there the portal shows a compact **Unlock your gateway** gate that accepts the owner sign-in or an access key.

## Download the Android app

- **Official Download on PhonePe Appstore:** [https://www.phonepeappstore.com/apps/productivity/httpphone/com.httpphone.gateway?page=details&id=com.httpphone.gateway](https://www.phonepeappstore.com/apps/productivity/httpphone/com.httpphone.gateway?page=details&id=com.httpphone.gateway) (store homepage: [phonepeappstore.com](https://www.phonepeappstore.com/))
- **Direct 9.3 MB APK:** `frontend/public/downloads/HTTPPhone.apk` in this repository, or `http://<your-ip>:8000/downloads/HTTPPhone.apk` from your local gateway.

## Deploy this website on GitHub Pages

1. Push this repository to GitHub.
2. Open **Settings → Pages → Deploy from branch**, choose `main` and `/ (root)`, and save.
3. The marketing site goes live at `https://mani1028.github.io/httpphone/` with zero VPS cost. The direct APK button serves `frontend/public/downloads/HTTPPhone.apk`, which `.gitignore` currently excludes (`frontend/public/downloads/*.apk`) — commit it with `git add -f frontend/public/downloads/HTTPPhone.apk` before pushing, or visitors can use the PhonePe Appstore button.

## Quick start

Needs: Docker Desktop, Python 3, Node 18+, and (for building the app) Java 17 + the Android SDK. Your computer and phone must be on the same Wi-Fi.

```sh
./httpphone up       # 1. starts the gateway, portal and HTTPPhone Voice Engine; prints the URLs
./httpphone phone    # 2. builds the lean release APK, installs it over USB if a phone is connected, publishes /downloads/HTTPPhone.apk
./httpphone pair     # 3. prints a pairing code + portal URL; enter both in the app
```

4. In the app open the **Dialer** tab → **Allow microphone** → wait for **Registered** → dial `*43` (two-way echo), or tap **API Echo Test**. Then send SMS or place calls with the API examples below.

First run creates `data/local/stack.env` with random dev secrets and your LAN IP; later runs never overwrite your values. Use `./httpphone up --test-number +<your number>` once to set the consenting test number.

| Command | What it does |
| --- | --- |
| `./httpphone up` | Start gateway + portal + HTTPPhone Voice Engine (auto-starts Docker Desktop on macOS) |
| `./httpphone phone` | Build the lean Android release app, install + launch it on a USB phone if connected, publish it at `/downloads/HTTPPhone.apk` |
| `./httpphone pair` | New pairing code + portal URL |
| `./httpphone key` | Print the local admin key (portal sign-in and API Bearer token) |
| `./httpphone test` | Run the SIP audio tests, check the live stack, print copy-paste `curl` examples |
| `./httpphone status` | What is running, URLs, connected phone |
| `./httpphone logs` | Follow gateway and voice engine logs |
| `./httpphone down` | Stop everything |

Without Docker, `./httpphone up --no-voice` still runs SMS and handset dialing.

## API examples

```sh
KEY=$(./httpphone key); BASE=$(./httpphone url)

# Send an SMS through the paired phone
curl -sS -X POST $BASE/v1/messages -H "Authorization: Bearer $KEY" -H "Idempotency-Key: demo-1" \
  -H 'Content-Type: application/json' -d '{"provider":"handset","recipient":"+1YOUR_TEST_E164","text":"Hello from HTTPPhone"}'

# Two-way SIP voice call to the built-in dialer; agent "echo" plays your voice back
curl -sS -X POST $BASE/v1/calls -H "Authorization: Bearer $KEY" -H "Idempotency-Key: demo-2" \
  -H 'Content-Type: application/json' -d '{"provider":"sim_sip","recipient":"+1YOUR_TEST_E164","agent":"echo","ttl":120}'

# Check a job
curl -sS $BASE/v1/activity -H "Authorization: Bearer $KEY"
```

Every send needs an `Idempotency-Key`: repeat the same key to get the original job instead of sending twice. Interactive OpenAPI docs are served at `/docs`.

## Lightweight & resource footprint

- **9.3 MB APK** — minified and resource-shrunk ARM64 release.
- **~50 MiB RAM** — the HTTPPhone Voice Engine container idles around 50 MiB.
- **No wireless debugging, Shizuku or root** — standard Android permissions only.
- **Efficient portal** — GZip-compressed responses, immutable caching for hashed static files, and UI polling that pauses while the browser tab is hidden. SIP audio threads stay off until a call is active.

## Project layout

| Path | What it is |
| --- | --- |
| `index.html` + `assets/` | **Marketing website** (static). Works from `file://`, GitHub Pages or any static server; the local gateway also serves it at `/site/`. "Run on your own computer — no VPS needed", 3-step local testing flow, channel comparison, API examples, and PhonePe Appstore + direct APK downloads. |
| `frontend/` | **Live web portal** (Vite + React). Built into `frontend/dist` and served by the gateway at `http://<host>:8000/`. Optional local testing dashboard. On your own computer it opens directly with no login. |
| `backend/` | Gateway API, queue, webhooks and portal hosting. |
| `mobile/` | Android app with the built-in SIP dialer. |
| `httpphone` | The `./httpphone` helper script. |

## Product shape

- **Portal** — Home, Send, Activity, Phones, Settings, Developers, OTP and Campaigns. Queues jobs and manages pairing, API keys and webhooks.
- **Android app** — Home, Dialer, Activity, Settings. Executes SMS/calls on the SIM and hosts the built-in SIP dialer.
- **Routes** — `handset` (real SIM SMS/calls), `sim_sip` (SIP voice to the in-app dialer), `web` (browser call links, see [WEB-CALLS.md](docs/WEB-CALLS.md)), plus a simulator for tests.

## Verify

```sh
./httpphone test
PYTHONPATH=backend .venv/bin/python -m unittest discover -s backend/tests -v
npm --prefix frontend run build
```

## Production pilot

Copy `.env.example` to `.env`, then `docker compose up --build -d` (or Uvicorn behind HTTPS). One gateway process per SQLite database. See [DEPLOYMENT.md](docs/DEPLOYMENT.md).

## License

[MIT](LICENSE). Third-party components: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
