# HTTPPhone

**HTTPPhone is an open-source, self-hosted gateway for SMS and calls from your own Android phone.** Install the app, pair it once, and drive everything through a small HTTP API. SMS and handset dialing run on the phone's SIM; two-way voice testing runs through the **built-in HTTPPhone SIP dialer** in the same app. No cloud per-message or per-minute cost while you develop.

[Developer contract](docs/DEVELOPER.md) · [SIP dialer guide](docs/BUILTIN-SIP-DIALER.md) · [Architecture](docs/MASTER-ARCHITECTURE-AND-FLOW-PLAN.md) · [Deploy and secure](docs/DEPLOYMENT.md) · [Physical phone](docs/PHYSICAL-PHONE.md) · [Test lab](docs/TEST-LAB.md)

## Quickstart (4 steps)

Needs: Docker Desktop, Python 3, Node 18+, and (for building the app) Java 17 + the Android SDK. Your computer and phone must be on the same Wi-Fi.

```sh
./httpphone up       # 1. starts the gateway, portal and HTTPPhone Voice Engine; prints the URLs
./httpphone phone    # 2. builds + installs the app over USB (or download it from the portal on the phone)
./httpphone pair     # 3. prints a pairing code; enter the portal URL + code in the app
```

4. In the app open the **Dialer** tab → **Allow microphone** → wait for **Registered** → dial `*43` (two-way echo), or tap **API Echo Test**. Then send SMS or place calls with `curl`:

```sh
KEY=$(./httpphone key); BASE=$(./httpphone url)
curl -sS -X POST $BASE/v1/messages -H "Authorization: Bearer $KEY" -H "Idempotency-Key: demo-1" \
  -H 'Content-Type: application/json' -d '{"provider":"handset","recipient":"+1YOUR_TEST_E164","text":"Hello from HTTPPhone"}'
curl -sS -X POST $BASE/v1/calls -H "Authorization: Bearer $KEY" -H "Idempotency-Key: demo-2" \
  -H 'Content-Type: application/json' -d '{"provider":"sim_sip","recipient":"+1YOUR_TEST_E164","agent":"echo","ttl":120}'
```

First run creates `data/local/stack.env` with random dev secrets and your LAN IP; later runs never overwrite your values. Use `./httpphone up --test-number +<your number>` once to set the consenting test number.

| Command | What it does |
| --- | --- |
| `./httpphone up` | Start gateway + portal + HTTPPhone Voice Engine (auto-starts Docker Desktop on macOS) |
| `./httpphone phone` | Build the Android app, install + launch it on a USB phone, publish it at `/downloads/HTTPPhone.apk` |
| `./httpphone pair` | New pairing code + portal URL |
| `./httpphone test` | Run the SIP audio tests, check the live stack, print copy-paste `curl` examples |
| `./httpphone status` | What is running, URLs, connected phone |
| `./httpphone logs` | Follow gateway and voice engine logs |
| `./httpphone key` | Print the local admin key (portal sign-in and API Bearer token) |
| `./httpphone down` | Stop everything |

Without Docker, `./httpphone up --no-voice` still runs SMS and handset dialing.

## Product shape

- **Portal** — Overview, Send, Voice, Activity, Phone gateway, API keys, webhooks. Queues jobs and manages pairing.
- **Android app** — Home, Dialer, Activity, Settings. Executes SMS/calls on the SIM and hosts the built-in SIP dialer.
- **Routes** — `handset` (real SIM SMS/calls), `sim_sip` (SIP voice to the in-app dialer), `web` (browser call links, see [WEB-CALLS.md](docs/WEB-CALLS.md)), plus a simulator for tests. Optional server WhatsApp: [SERVER-WHATSAPP.md](docs/SERVER-WHATSAPP.md).

## Core loop

1. **Host** the portal (`./httpphone up`, or VPS/Docker for production).
2. **Pair** the app with portal URL + 8-digit code.
3. **Your backend** calls `POST /v1/messages` or `POST /v1/calls`.
4. **App** polls, sends the SMS or dials, reports status.
5. **Webhook** — signed job events to your site.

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
