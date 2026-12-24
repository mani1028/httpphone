# HTTPPhone developer contract

HTTPPhone connects **your SIM, HTTP API, and signed webhooks**.

For a call where an AI agent speaks through your Android SIM, see [Bluetooth SIM + AI setup](BLUETOOTH-VOICE.md).

Your website is the control plane. The portal pairs phones and manages keys. The Android companion is the continuous transport.

## Unified API

| Method | Path | Result |
| --- | --- | --- |
| POST | `/api/v1/sms/send` | Queue one SMS |
| POST | `/api/v1/voice/call` | Queue one voice call |
| POST | `/api/v1/whatsapp/send` | Queue a WhatsApp message |
| GET | `/api/v1/connections` | Visible phones and configured server accounts |
| GET | `/api/v1/activity?offset=0&limit=20` | Combined job history, incoming SMS and WhatsApp, and total |
| GET | `/api/v1/status` | Workspace capabilities and limits |

Use the existing Bearer key and one Idempotency-Key per outbound request. Repeating the same request on its legacy alias returns the same job. A 202 confirms that HTTPPhone queued the request. Use activity or signed webhooks to follow its outcome. Android SMS inboxes remain available through their existing endpoints. See [server WhatsApp](SERVER-WHATSAPP.md) for provider fields.

## Product rules

1. Gateway operations are reachable through the documented API paths with a scoped Bearer key.
2. Prefer `provider: "handset"` once a phone is paired. Use the simulator for local tests.
3. Configure webhooks in the portal (`PUT /v1/webhooks`) or via `HTTPPHONE_WEBHOOK_*` for the live workspace.
4. Keep keys and webhook secrets on your server — never in browsers or mobile clients.

## Auth

```http
Authorization: Bearer <API_KEY>
Idempotency-Key: <unique-request-id>   # required for create/dispatch POSTs
```

| Scope | Use |
| --- | --- |
| `dispatch` | SMS, calls, cancel, hangup, read activity |
| `otp` | Issue and verify OTP |
| `marketing` | Consent + campaigns |
| `optout` | Marketing opt-out only |
| `read` | Activity and metrics |
| `admin` | Settings, keys, pairing, webhooks |

### Portal sign-in (browser sessions)

The portal uses cookie sessions instead of pasted keys; your backend keeps using Bearer keys.

| Endpoint | Purpose |
| --- | --- |
| `GET /v1/auth/state` | `{setup_required, passkeys, session}`; the portal's first call |
| `POST /v1/auth/setup` | First account: `{setup_code, username, password}`. The code is in `setup-code.txt` beside the database |
| `POST /v1/auth/login` | `{username, password}` sets the `hp_session` cookie and returns `{csrf}` |
| `POST /v1/auth/passkey/options`, `/passkey/login` | Usernameless passkey sign-in |
| `POST /v1/auth/logout` | Ends the session on the server |
| `POST /v1/auth/password` | Change password (other sessions are revoked) |
| `GET/POST/DELETE /v1/auth/passkeys…` | List, add, remove passkeys |

Cookie-authenticated `POST`/`PUT`/`DELETE` requests must send `X-CSRF-Token` (from login/state) and a same-origin `Origin`, otherwise `403`. Bearer requests need neither. A session acts as `admin` for its workspace. Forgotten password: run `python -m httpphone.admin reset-password --username NAME` on the server.

## Core endpoints

| Goal | Call |
| --- | --- |
| Send SMS | `POST /v1/messages` with `"channel": "sms"` (default) |
| Send WhatsApp from the paired phone (testing, free) | `POST /v1/messages` with `"channel": "whatsapp"` and `"provider": "handset"`. See [WHATSAPP-PHONE.md](WHATSAPP-PHONE.md) |
| Place call | `POST /v1/calls` |
| Real-time voice test, no carrier (browser) | `POST /v1/calls` with `"provider": "web"`, see [WEB-CALLS.md](WEB-CALLS.md) |
| Track job | `GET /v1/activity/{sms\|voice\|whatsapp}/{id}` (same shape for every channel) |
| Webhook config | `GET/PUT/DELETE /v1/webhooks` |
| Pair phone | `POST /v1/handset/pairing-code` (adds a phone; up to 10 per workspace). See [PHONES.md](PHONES.md) |
| Audit log | `GET /v1/audit` (admin) |
| Erase a person | `DELETE /v1/recipients/{+E164}` (admin) |
| Status | `GET /v1/status` |

Interactive OpenAPI: `/docs`.

### Activity history filters

`GET /v1/activity/{sms|voice|whatsapp}` accepts `channel`, `status`, `provider`, `recipient`, `limit` (max 100), `offset` (max 10000), and optional `since` / `until` (Unix seconds; `since` must not exceed `until`). `channel` is part of the path. The response body is unchanged. The total number of matching rows is returned in the `X-Total-Count` header. Each row and `GET /v1/activity/{channel}/{id}` also carry `text`, the message (or spoken text) while it is retained (`HTTPPHONE_MESSAGE_TEXT_DAYS`, default 30; empty afterwards, and always empty for OTP, which never stores the code).

### Website login with OTP (SMS or WhatsApp)

Use a scoped **`otp`** key on your server only. Bind `challenge_id`, `recipient`, and `purpose` to your login session before calling verify.

1. `POST /v1/otp` with `provider: "simulator"` to test verification, or `"handset_whatsapp"` to send the code from a paired phone in a controlled test, plus `Idempotency-Key`.
2. Poll `GET /v1/otp/{id}` or wait for a signed job webhook until delivery is `sent` or `delivered`.
3. `POST /v1/otp/{id}/verify` with `{"code":"123456"}`.
4. Issue your session only when the body has `"verified": true`, matching `recipient` and `purpose`, and `mode: "live"` for production.

Record **`PUT /v1/consent`** with `channel: whatsapp` or `sms` before service messages. Simulated campaigns need **`PUT /v1/marketing-consent`** per channel (`sms`, `voice`, or `whatsapp`).

### Phone-side outcome reporting

The app reports `sent`, `delivered`, `ringing`, `answered`, `completed` or `failed` to `POST /v1/handset/jobs/{id}/result`. A failure may carry `reason`: `sms_limit`, `radio_off`, `no_service`, `invalid_message`, `generic_failure`, `permission`, `sim_unavailable`, `delivery_failed`, `message_too_long` or `dial_failed`; the portal shows the matching explanation on the job. A report the gateway refuses for good (409 or 422) is dropped by the app so it cannot block later messages; 429 and network errors are retried. A call that is still `ringing` or `answered` two hours after its last report becomes `unknown`. The app's Messages and Calls lists read `POST /v1/handset/activity` (phone token; `channel`, `status`, `recipient`, `since`, `limit` max 50, `offset`), which returns this phone's jobs with the same statuses as the portal, numbers masked and no message text.

### Failed-login and pairing limits

- From its 10th unknown key within 5 minutes, an address receives `429` (with `Retry-After`) instead of `401`; valid keys are unaffected.
- `POST /v1/handset/pair` takes an 8-digit code (6-digit codes issued by older gateways are still accepted). After 5 failed attempts from one address or 12 from all addresses in 10 minutes, every attempt returns `429` until the window passes.
- Behind a proxy set `HTTPPHONE_TRUST_PROXY` so addresses are read from `X-Forwarded-For`; otherwise that header is ignored. See [DEPLOYMENT.md](DEPLOYMENT.md).

### Audit log and erasure

- `GET /v1/audit?limit=50&offset=0` returns `{id, ts, actor, action, target, address, detail}`, newest first. `actor` is `bootstrap:<workspace>`, `key:<id>` or `phone:<id>`. Targets are key ids or masked numbers, never secrets.
- `DELETE /v1/recipients/%2B919876543210` deletes the number's jobs, events, OTP challenges, received texts, consent and marketing records, queued webhook payloads and campaign list entries, and returns the counts removed. Idempotent.
- API keys are issued with the prefix `hp_`; keys issued earlier (`a4c_`) stay valid.

### Rate limit

One limit per workspace covers SMS, voice and OTP requests (promotions excluded) in any rolling 60 seconds.

- Default: `HTTPPHONE_LIMIT_PER_MINUTE` (15). An admin key can override it with `PUT /v1/settings` and `{"limit_per_minute": 1-120}`. Send `null` to return to the default; omit the field to leave it unchanged.
- `GET /v1/status` returns `limit_per_minute` (effective), `limit_default`, `limit_max`, `limit_used` (requests in the last minute), `phone_sms_per_minute` and `phone_sms_ceiling`.
- When exceeded the API answers `429` with a `Retry-After` header (seconds) and the message "Workspace rate limit reached (N per minute). Retry in Xs." Clients should wait that long and retry with the same `Idempotency-Key`.
- The paired phones share it: `POST /v1/handset/pull` returns `sms_per_minute`, the workspace limit divided by the online phones and capped at `phone_sms_ceiling` (25), because Android itself allows about 30 SMS parts a minute to non-default SMS apps. The phone can also change the shared limit: `POST /v1/handset/limit` with the phone token and `{"limit_per_minute": 1-25}` stores it for the workspace (the portal shows it within a few seconds, and the audit log records the phone as the actor); the pull response returns `limit_per_minute` and `sms_per_minute`. The app's chips (5, 10, 15, 20, 25 a minute) use this call; its separate "Off" switch only disables the phone's own pacing.

### Handset protocol additions (backward compatible)

- `POST /v1/handset/pull` accepts an optional body `{"channels": ["sms"] | ["voice"] | ["sms","voice"]}`. Omit it to receive any job. The Android app sends `["voice"]` while its SMS safety limit is holding messages back.
- `POST /v1/handset/jobs/{job_id}/result` accepts an optional `reason`: `sms_limit`, `radio_off`, `no_service`, `invalid_message` or `generic_failure`. It sets the human-readable failure detail on the job.

## Minimal handset SMS

```bash
curl -X POST https://YOUR_HOST/v1/messages \
  -H "Authorization: Bearer $HTTPPHONE_API_KEY" \
  -H "Idempotency-Key: demo-order-1" \
  -H "Content-Type: application/json" \
  -d '{
    "provider": "handset",
    "recipient": "+919876543210",
    "text": "Your order is confirmed."
  }'
```

## Minimal handset dial

```bash
curl -X POST https://YOUR_HOST/v1/calls \
  -H "Authorization: Bearer $HTTPPHONE_API_KEY" \
  -H "Idempotency-Key: demo-call-1" \
  -H "Content-Type: application/json" \
  -d '{
    "provider": "handset",
    "recipient": "+919876543210"
  }'
```

Keep the companion gateway running so jobs are claimed continuously.

## Webhooks

`PUT /v1/webhooks` with HTTPS `url`, `secret` (≥32 chars), and `enabled`.

Job status payload fields: `delivery_id`, `event_id`, `job_id`, `workspace`, `channel`, `provider`, `status`, `created`.

Inbound SMS payload (`type: "message.received"`): `delivery_id`, `workspace`, `channel`, `provider`, `sender`, `message`, `received_at`, `created`.

Verify `X-Connect-Signature` as `sha256=` + hex HMAC-SHA256 of `X-Connect-Timestamp + "." + raw_body`. Reject stale timestamps. Deduplicate by `delivery_id`. Delivery is at-least-once with bounded retries.

## Status model

SMS: `queued` → `dispatching` → `sent` → `delivered` (or `failed` / `expired` / `cancelled`).

Voice (handset): `queued` → `dispatching` → `ringing` → `answered` → `completed`.

`POST /v1/calls` accepts optional `ttl` (seconds the job may run, 30–3600, default **600** / 10 minutes).

Do not invent a new Idempotency-Key after an unknown provider outcome — reuse the original key only when the previous result was never confirmed.

## Workflow

1. Run the gateway, open the portal and create the first account with the setup code (or use an admin key).
2. Create a `dispatch` API key for your website.
3. Pair Android with the 8-digit code; start the gateway (stays running).
4. Save your webhook URL in **Webhooks**.
5. Authorize recipients, then send `handset` SMS/calls from your backend.
