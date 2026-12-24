# HTTPPhone

**HTTPPhone is a self-hosted gateway that turns your own Android phone into an SMS, two-way voice and WhatsApp gateway, controlled from a web portal or a small HTTP API.** Install the lean Android app, pair it once, and send SMS, place calls with **built-in two-way SIP voice**, and queue WhatsApp messages — all from your own computer or server. There is no per-message or per-minute cloud cost while you develop.

[Developer contract](docs/DEVELOPER.md) · [SIP dialer guide](docs/BUILTIN-SIP-DIALER.md) · [Architecture](docs/MASTER-ARCHITECTURE-AND-FLOW-PLAN.md) · [Deploy and secure](docs/DEPLOYMENT.md) · [Physical phone](docs/PHYSICAL-PHONE.md) · [Test lab](docs/TEST-LAB.md)

## Highlights

- **Lean ~9.3 MB Android app** — a minified, resource-shrunk `arm64-v8a` release build.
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

## How the portal works

```text
 Your App / API  ──HTTP──▶  HTTPPhone Portal  ──▶  Android Phone
 (portal clicks,            (queues jobs, live      (SMS · 2-way SIP voice · WhatsApp)
  curl / REST)               logs, webhooks)   ◀──  status, incoming SMS, call audio
```

1. **Start the gateway.** Run `./httpphone up` on your computer or server. It starts the portal, the API and the HTTPPhone Voice Engine, and prints the portal URL.
2. **Install & pair the 9.3 MB Android app.** On the phone, open the portal URL and download `HTTPPhone.apk` (or run `./httpphone phone` with the phone on USB). In the app, enter the portal URL and the 8-digit pairing code from `./httpphone pair`. No wireless debugging, no Shizuku, no root.
3. **Send SMS, 2-way SIP calls & WhatsApp.** Use the web portal or simple HTTP API calls (`curl` / REST). The phone picks up each job, sends or dials, and reports back; follow live delivery logs in **Activity**. Optional signed webhooks deliver the same events to your backend.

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
| `index.html` + `assets/` | **Marketing website** (static). Works from `file://`, GitHub Pages or any static server. Animated hero, live flow diagram, "How our HTTPPhone Portal works", channel comparison and API examples. |
| `frontend/` | **Live web portal** (Vite + React). Built into `frontend/dist` and served by the gateway at `http://<host>:8000/`. Signed-out visitors see an animated landing page with the sign-in card. |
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
