# HTTPPhone website release

## Product plan

HTTPPhone is an **API-first automation platform** for developers (same idea as httpSMS, with voice, OTP and campaigns). Your website backend calls HTTPPhone over HTTPS. HTTPPhone queues the request, selects the configured provider and records the result. The portal is a thin operator UI for the same gateway — not a separate product.

See [DEVELOPER.md](DEVELOPER.md) for the short developer contract.

| Capability | Website release | Live prerequisite |
| --- | --- | --- |
| Service SMS | Send, track and cancel queued requests. Use the portal or HTTP API. | Approved MSG91 service template, or an authorized Android SMS gateway. |
| Voice | Send spoken notices through Plivo. Connected AI4Calling agents are optional. View and end calls. | Plivo account, approved caller ID, public HTTPS callbacks and an AI4Calling broker for agent calls. |
| OTP | Issue and verify six-digit codes. Codes expire after five minutes, are single-use and lock after five incorrect attempts. | Dedicated approved MSG91 template and server-side secret. |
| Promotional SMS | Create a draft, enter up to 100 recipients, collect explicit opt-in, launch, stop and see per-recipient status. | Approved MSG91 promotional template and approved sender and routing setup. |
| Promotional voice | Create and track opt-in voice campaigns. The script and caller ID come from the server operator. | An approved promotional voice route and caller ID, approved script and reachable Plivo callbacks. |
| WhatsApp | Service (`POST /v1/whatsapp/messages`), OTP (`provider: msg91_whatsapp`), and promo campaigns on channel `whatsapp`. | MSG91 WhatsApp integrated number, approved authentication / marketing / utility templates, `HTTPPHONE_OTP_SECRET`, webhook secret, and marketing opt-in per recipient. |
| Mobile app | Website-first release. The browser portal can be used on a phone. | Build a companion app after web and carrier acceptance. |

MSG91 and Plivo are cloud providers. They can serve the website without a companion app. The Android SMS provider uses a physical handset running SMS Gateway for Android. See [the phone setup guide](PHYSICAL-PHONE.md). A live provider account and the correct route still need to be configured and validated.

The existing SQLite database migrates on launch. Run a single gateway process per database. The server starts with simulator support alone when live environment variables are empty. Provider credentials belong to the one live workspace set in server configuration.

## Permissions

| Key | Allowed uses |
| --- | --- |
| Administrator | All workspace controls, settings, API-key management and integration health. |
| Read | View activity and metrics. |
| Dispatch | Read activity, send service SMS, place calls, cancel queued dispatches and request hangup. |
| OTP | Issue, read and verify OTP challenges. |
| Marketing | Manage promotional opt-ins and opt-outs, draft, launch and stop campaigns, and view campaign delivery details. |
| Opt-out | Record opt-outs only. Suitable for a customer preference page called through your website backend. |

Use the narrowest server-side key for each website integration. Issue and verify OTP only as part of a user-initiated flow. Keep the challenge ID with the initiating session. Before completing login or another operation, check the returned verified flag, live mode, recipient and purpose against that session. Simulator code `123456` demonstrates the interface and always returns `verified: false` with `simulation_passed: true`. It cannot authorize a website login.

SMS and Voice require no browser permission. The provider performs delivery. Workspace opt-ins are separate for service activity and promotions, and promotional opt-ins are separate for SMS and voice. A marketing opt-out overrides its prior opt-in. A campaign checks permission at launch and again before handing a job to the provider. Stopping a campaign cancels its queued jobs. A provider request already sent cannot be recalled by stopping the campaign.

## Try locally

For a fresh checkout, install the dependencies following the README. In the current workspace, dependencies are already prepared.

```sh
cd /Users/visys/Desktop/httpsvoice
npm --prefix frontend run build
export HTTPPHONE_ADMIN_KEYS="$(.venv/bin/python -c 'import json,secrets; print(json.dumps({"local":secrets.token_urlsafe(32)}))')"
.venv/bin/python -c 'import json,os; print(json.loads(os.environ["HTTPPHONE_ADMIN_KEYS"])["local"])'
PYTHONPATH=backend .venv/bin/python -m uvicorn httpphone.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Open [HTTPPhone](http://127.0.0.1:8000/) and use the printed key. All test examples below use the simulator.

1. **SMS** and **Voice**. Submit a request for `+12025550123`; check Delivered for SMS or Completed for Voice.
2. **OTP**. Request a code for the same number with purpose `login`. When ready, enter `123456` and check for Simulation passed.
3. **Campaigns**. Record a simulator SMS opt-in for the same number. Create a draft, launch, refresh the campaign and inspect the recipient result. Record an opt-out and verify launch of a new draft is refused.
4. **Developers**. Use [OpenAPI](http://127.0.0.1:8000/docs) to try the endpoints with a scoped key.

## Call the API from your website

Send OAuth-style bearer credentials with the Authorization header. Keep API keys in your server environment. The website backend can call HTTPPhone without embedding its keys in frontend JavaScript.

| Operation | HTTP method and path | Key |
| --- | --- | --- |
| Send service SMS | `POST /v1/messages` | Dispatch |
| Place voice call | `POST /v1/calls` | Dispatch |
| Request a hangup | `POST /v1/calls/{job_id}/end` | Dispatch |
| Track job | `GET /v1/activity/{channel}/{job_id}` | Read or Dispatch |
| Issue OTP | `POST /v1/otp` | OTP |
| Read OTP state | `GET /v1/otp/{id}` | OTP |
| Verify OTP | `POST /v1/otp/{id}/verify` | OTP |
| Save promotional permission | `PUT /v1/marketing-consent` | Marketing |
| Unsubscribe | `PUT /v1/marketing-opt-out` | Opt-out |
| Create draft | `POST /v1/campaigns` | Marketing |
| Launch or stop | `POST /v1/campaigns/{id}/launch` or `POST /v1/campaigns/{id}/stop` | Marketing |
| Track per-recipient results | `GET /v1/campaigns/{id}` | Marketing |

For SMS, Voice and OTP issue requests, generate an `Idempotency-Key` for each new user action and retain it across retries. Repeat the original payload when retrying. A changed payload with the same key returns 409.

```sh
curl -sS http://127.0.0.1:8000/v1/messages \
  -H "Authorization: Bearer $HTTPPHONE_DISPATCH_KEY" \
  -H 'Idempotency-Key: order-582-sms-v1' -H 'Content-Type: application/json' \
  -d '{"recipient":"+12025550123","provider":"simulator","text":"Order 582 is ready"}'
```

Swap the endpoint to `/v1/calls` for spoken notices. The request can include `text` or an `agent` identifier for a configured live AI4Calling integration. An accepted API submission returns a job, then the portal and API show provider events as they arrive. An unresolved Plivo call becomes Unknown after 15 minutes without a provider update. Unknown status does not trigger another call.

To issue OTP, send `{"recipient":"+12025550123","provider":"simulator","purpose":"checkout"}` to `/v1/otp` with an OTP key and an idempotency key. Use the returned ID for `POST /v1/otp/{id}/verify` with `{"code":"123456"}`.

## Live provider setup

### MSG91 cloud SMS

Configure separate approved templates for service, OTP, and promotion. Put the matching MSG91 flow IDs in `HTTPPHONE_MSG91_SERVICE_TEMPLATE`, `HTTPPHONE_MSG91_OTP_TEMPLATE`, and `HTTPPHONE_MSG91_PROMO_TEMPLATE`. Each template must expose one variable called `VAR1`. Service and promotion send at most 120 characters in `VAR1`. OTP sends only the generated six-digit code. Configure the sender, fixed content and route at the provider.

Set `HTTPPHONE_MSG91_KEY`, `HTTPPHONE_LIVE_WORKSPACE`, and independent secrets for OTP derivation and the MSG91 webhook. In **Webhook (New)** configure **On Report Received** to POST JSON to `/v1/msg91/delivery` over HTTPS and add the `X-Connect-MSG91-Secret` header. Check the provider request reference and number in the first controlled delivery. API acceptance alone does not establish delivery. The release currently enables MSG91 for Indian destinations.

[MSG91 Send SMS](https://docs.msg91.com/sms/send-sms) · [MSG91 delivery webhooks](https://msg91.com/help/webhook-new/how-to-receive-sms-delivery-reports-via-webhook-new)

### Plivo voice

Set the existing Plivo credentials, service caller ID and public HTTPS origin. For promotions, set `HTTPPHONE_VOICE_PROMO_FROM` to an operator-approved promotional caller ID and `HTTPPHONE_VOICE_PROMO_SCRIPT` to the approved content. This is an explicit operator configuration. Confirm the provider permits this route for your account and destination before activating it. Use the separate provider integration guide for callbacks and the AI4Calling agent broker.

[Plivo Calls API](https://www.plivo.com/docs/voice/api/calls) · [Plivo speech XML](https://www.plivo.com/docs/voice/xml/audio-output)

### India commercial rollout

For Indian bulk or commercial traffic, confirm sender onboarding, DLT registration, headers, template registration and consent rules with your provider before launch. Keeping a consent reference in the portal does not replace carrier-side registration. Marketing messages and calls should use only approved sender routes. Keep promotions out of OTP and service templates.

[TRAI Advice to Senders](https://www.trai.gov.in/advice-to-senders)

## Release acceptance

| Gate | Result |
| --- | --- |
| Local backend tests using a real SQLite database and provider HTTP mocks | 25 automated tests passed. |
| Compiled web portal | Build passed. The DOM harness exercised sign-in, SMS and Voice simulator, OTP request and verification, opt-in, launch and stop. |
| Provider accounts and actual delivery | Required before live launch. Test real SMS, OTP, voice speech, delivery receipts, opt-out and campaign stop with approved recipients. |
| Production deployment | Verify HTTPS callbacks, fresh installation, process restart, database backup, sender routing and browser layouts in staging. |
| Later phases | Companion app and official WhatsApp Business integration. |
