# HTTPPhone

**HTTPPhone is an open-source, self-hosted gateway for SMS, voice calls, and WhatsApp, with Android phone support, signed webhooks, and a built-in simulator.**

Install the companion app, configure the portal, and point your website at the HTTP API. Outbound SMS and dialed calls leave through the SIM on the phone. Status events POST back to your webhook so automation stays on your site — continuous, like httpSMS with voice included.

**Real-time voice test, no carrier:** a [web call](docs/WEB-CALLS.md) connects a browser to a voice agent over HTTPS.

**No local Linux required for web voice:** Open **Voice → Create web call** to speak from any phone browser over HTTPS. This does not dial a number. See [VPS voice options](docs/VPS-VOICE.md) if a real SIM or phone number is required.

**AI on a real SIM call (pilot):** Use [SIM + AI over Bluetooth](docs/BLUETOOTH-VOICE.md), a nearby Linux bridge and a published AI4Calling agent. Developers keep the same HTTPPhone key and signed webhooks. The APK alone cannot relay Android cellular call audio. The published agent controls the call duration (10 minutes by default). The simulator remains the free default; live SIM and AI charges may apply.

[Developer contract](docs/DEVELOPER.md) · [Deploy and secure](docs/DEPLOYMENT.md) · [Architecture](docs/ARCHITECTURE.md) · [Physical phone](docs/PHYSICAL-PHONE.md) · [QA](docs/QA-AND-MOBILE.md)

## Core loop

1. **Portal** — create API keys, pair a phone (8-digit code), set an HTTPS webhook.
2. **Your website** — `POST /v1/messages` or `POST /v1/calls` with `provider: "handset"`.
3. **Android companion** — foreground gateway keeps polling, sends SMS or dials, reports status.
4. **Webhook** — signed job events update your application without polling.
5. **Optional AI voice route** — for the Linux Bluetooth bridge, use `provider: "bluetooth"`. Use Android **Settings → Call connection** for pairing and network shortcuts, and configure the agent and test number once on the server.


Pair a handset for SIM delivery, use the simulator for testing, or configure an existing Android Local Server for SMS. WhatsApp via the paired app is experimental.

## Run locally

```sh
cd /Users/visys/Desktop/httpsvoice
.venv/bin/python scripts/run_local.py
```

Fresh checkout:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
npm --prefix frontend ci
.venv/bin/python scripts/run_local.py
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/). Your terminal shows the **Admin access key** and, on a fresh server, the **Account setup code**. Keep the startup output private. The account setup code is used once to create the first account. API key secrets are managed separately in the portal.

### 1. Create an account or sign in with an access key

- **Create the first account with the setup code.** On the portal's **Create your admin account** screen, paste the **Account setup code** from startup. Choose a username and a password of at least 12 characters. Select **Create account and open workspace**. On later visits, sign in with that username and password.
- **Create an account from the admin access key.** On the sign-in screen, choose **I have an access key instead** (or switch to the access-key option). Paste the **Admin access key** from startup. In the portal, open **Settings → Account & sign-in**, fill in a username and password, and select **Create sign-in**. Sign out and sign back in with the new username and password.
- **Using Docker.** Run `docker compose logs gateway` and look for **Account setup code**. If you configured `HTTPPHONE_ADMIN_KEYS`, use the value for your workspace to sign in with an access key.

### 2. Pair an Android phone

1. Install and open the HTTPPhone Android companion. The phone must be able to reach your gateway. For local testing with a physical phone on the same trusted Wi-Fi, start the local launcher with `--lan YOUR_MAC_LAN_IP` and use the printed website address. The phone's `127.0.0.1` points to the phone itself.
2. In the portal, choose **Add phone** on Home or open **Phones → Add phone**. Name the phone, select its channels under **Phone channels**, and choose **Create pairing code**.
3. In the Android app, enter the gateway address and the 8-digit pairing code. Choose the services you want this phone to handle, or use portal settings. Complete the permission checklist and tap **Start gateway**.
   Choose **SMS only** or **Calls only** to show and run only the service you need. Workspace defaults can be changed in portal Settings.
4. Wait for the phone to show **Online** in the portal. To add another phone, open **Phones → Add phone** and generate a new code. Select a phone to view its activity or change its settings.

### 3. Send a test and connect your application

1. Open **SMS** in the portal, choose **Send SMS**, and select **Test**. Submit a test message and check **Activity**. Test mode simulates the result without sending through the phone.
2. To try the paired phone, choose **Live** and the handset route. Send one message to a test number you have permission to contact. For WhatsApp through the phone, see [WhatsApp setup](docs/WHATSAPP-PHONE.md).
3. Open **API keys → Create key**. Use the **Dispatch** scope to send messages and copy the secret into your application's server environment as `HTTPPHONE_API_KEY`. For an encrypted key, open **Manage → View secret → Copy secret** to copy it again. If you lost an older secret, **Rotate secret** issues a new one and invalidates the old one. The local launcher configures encryption automatically. For self-hosting, configure `HTTPPHONE_DATA_KEY` before creating or rotating keys.
4. See the [developer contract](docs/DEVELOPER.md) for API examples and use **Webhooks** to receive delivery updates.

## Verify

```sh
PYTHONPATH=backend .venv/bin/python -m unittest discover -s backend/tests -v
npm --prefix frontend run build
gitleaks detect --source . --no-git --redact -c .gitleaks.toml
```

## Pilot

Copy `.env.example` to `.env`, then `docker compose up --build -d` (or Uvicorn behind HTTPS). One gateway process per SQLite database.

## License

[MIT](LICENSE). Third-party components are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
