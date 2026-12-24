# Live integration guide

The normal product path is the single HTTPPhone Android app for SMS, SIM call control, and the portal session. The app does not require Bluetooth or a second companion app.

The call-audio-to-agent path remains device-dependent: Android must grant HTTPPhone an approved in-call audio route. The app reports a clear unsupported state when the handset does not expose that route; it must not silently claim that portal audio is connected.

See the [developer integration roadmap](DEVELOPER-INTEGRATION-PLAN.md) for the simulator-first setup, current route support, and planned provider adapters.

Start with the simulator and the README. Configure live traffic in one named workspace using `HTTPPHONE_LIVE_WORKSPACE`. For Indian commercial messaging or calling, confirm the sender, operator, registration, route and consent requirements before enabling a live connection. A consumer SIM and a recorded opt-in alone do not establish commercial authorization. [TRAI sender guidance](https://www.trai.gov.in/advice-to-senders) · [TRAI UCC FAQ](https://www.trai.gov.in/faqcategory/unsolicited-commercial-communicationsucc)

## Android SMS

1. Install the upstream [SMS Gateway for Android](https://github.com/capcom6/android-sms-gateway/releases) on an authorized test handset and enable **Local Server**. Grant messaging permissions for the features you intend to use. Do not open its port to the public Internet.
2. Confirm the gateway can reach the phone over an isolated LAN or private tunnel. Copy the Local Server URL and Basic credentials to `HTTPPHONE_SMS_URL`, `HTTPPHONE_SMS_USER`, and `HTTPPHONE_SMS_PASS`. Keep the path prefix shown by your installed version's API reference if it uses one.
3. Select Android SIM when sending. Keep the SIM slot blank for the device default or choose 1 or 2. Use **Integrations → Check device health** to run a read-only probe.
4. For incoming and status events, copy the app's webhook signing key to `HTTPPHONE_ANDROID_WEBHOOK_SECRET`, then restart HTTPPhone. Set the phone clock automatically. Register `sms:received`, `sms:sent`, `sms:delivered` and `sms:failed` individually against a reachable HTTPS URL at `/v1/android/events` using the upstream phone API or UI.
5. Open the portal SMS inbox and load signed events. The admin-only live lookup at `GET /v1/inbox` proxies the phone's current SMS inbox on versions supporting that API.

Status callbacks use the upstream signature convention and a five-minute timestamp window. Exact inbound retries are deduplicated by workspace, Android device and webhook event ID. Outbound status is also polled for up to 24 hours, using the provider ID or the original gateway job ID. With polling only, use observed delivery timestamps as a separate measurement from dispatch.

[Local Server mode](https://docs.sms-gate.app/getting-started/local-server/) · [Webhooks and signing](https://docs.sms-gate.app/features/webhooks/) · [Status tracking](https://docs.sms-gate.app/features/status-tracking/)

## Developer status webhooks

Configure an HTTPS callback in the portal (**Webhooks** → `PUT /v1/webhooks`) or set `HTTPPHONE_WEBHOOK_URL` and `HTTPPHONE_WEBHOOK_SECRET` for the live workspace. Portal settings take precedence when present.

Job status bodies contain `delivery_id`, `event_id`, `job_id`, `workspace`, `channel`, `provider`, `status`, and `created`. Inbound SIM messages use `type: "message.received"` with `sender`, `message`, and `received_at`. Verify `X-Connect-Signature` as `sha256=` followed by the hex HMAC-SHA256 of `X-Connect-Timestamp + "." + raw_body`. Reject stale timestamps and deduplicate by `delivery_id`. The worker retries non-2xx responses with bounded backoff. Delivery is at least once and can arrive out of order after retries. Fetch the current API state when order matters. Handset SMS, dial jobs, and companion inbound SMS are included whenever a webhook target is configured.

## Application environment

Your product backend needs only these (not the gateway's own `HTTPPHONE_ADMIN_KEYS`):

```env
HTTPPHONE_API_BASE_URL=http://127.0.0.1:8000
HTTPPHONE_API_KEY=paste-secret-from-API-keys-page
HTTPPHONE_PROVIDER=handset
```

## API example

```sh
curl -sS "$HTTPPHONE_API_BASE_URL/v1/messages" \
  -H "Authorization: Bearer $HTTPPHONE_API_KEY" \
  -H 'Idempotency-Key: sms-test-001' \
  -H 'Content-Type: application/json' \
  -d "{\"provider\":\"${HTTPPHONE_PROVIDER:-handset}\",\"recipient\":\"+12025550123\",\"text\":\"Hello\"}"
```

Python helper: `examples/python_connect.py` (`pip install requests`).

Use `GET /v1/activity/sms/<id>` for SMS, `GET /v1/activity/voice/<id>` for voice and `GET /v1/metrics` for the past 24 hours of workspace status counts.
