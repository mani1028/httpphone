# Live integration guide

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

## Plivo Voice

Set `HTTPPHONE_PLIVO_ID`, `HTTPPHONE_PLIVO_TOKEN`, and the approved E.164 `HTTPPHONE_PLIVO_FROM` number. Set `HTTPPHONE_PUBLIC_URL` to the exact public HTTPS origin, with no path. The reverse proxy must preserve the path and query encoding and must not log callback URLs. HTTPPhone submits one request per job with ring, answer, and hangup callbacks. Start with a consented test number and omit the agent ID to use the spoken greeting.

Calls configured with an agent request a session from AI4Calling before dialing. A failure to create a session stops dispatch. **End call** uses the call UUID once available. Before ringing, it can request cancellation by the Plivo request ID. Final status comes from the signed callback. Handle unknown outcomes through Plivo records before submitting a fresh call.

[Plivo outbound calls](https://www.plivo.com/docs/voice/api/calls) · [V3 signature validation](https://www.plivo.com/docs/voice/concepts/signature-validation)

## AI4Calling session broker

The following is the proposed connector contract implemented on the HTTPPhone side. Configure the existing runtime, or add a thin broker to it, to implement this exact contract before enabling Lakshmi or another agent.

```http
POST <HTTPPHONE_AGENT_URL>
Authorization: Bearer <HTTPPHONE_AGENT_TOKEN>
Idempotency-Key: <HTTPPhone job id>
Content-Type: application/json
```

```json
{
  "id": "a4c-job-id",
  "workspace": "studio",
  "agent_id": "lakshmi",
  "transport": "plivo"
}
```

Return a 2xx response with a scoped, short-lived media URL.

```json
{"media_url":"wss://media.example.com/plivo/session-token"}
```

The hostname must match `HTTPPHONE_AGENT_MEDIA_HOST`. The runtime must authorize the workspace and agent, verify the Plivo WebSocket upgrade, deduplicate session creation and bind the session to the first legitimate call stream. Keep the token long enough for ringing and connection setup, then allow an active call to complete before expiring the session. Handle stream start, media, stop and outbound playback using Plivo's protocol. Put speech metrics and conversation outcomes in AI4Calling.

[Plivo call-control XML](https://www.plivo.com/docs/voice-agents/audio-streaming/xml/call-control) · [Plivo media protocol](https://www.plivo.com/docs/voice-agents/audio-streaming/concepts/audio-streaming-reference)

## Developer status webhooks

Configure an HTTPS callback in the portal (**Webhooks** → `PUT /v1/webhooks`) or set `HTTPPHONE_WEBHOOK_URL` and `HTTPPHONE_WEBHOOK_SECRET` for the live workspace. Portal settings take precedence when present.

Job status bodies contain `delivery_id`, `event_id`, `job_id`, `workspace`, `channel`, `provider`, `status`, and `created`. Inbound SIM messages use `type: "message.received"` with `sender`, `message`, and `received_at`. Verify `X-Connect-Signature` as `sha256=` followed by the hex HMAC-SHA256 of `X-Connect-Timestamp + "." + raw_body`. Reject stale timestamps and deduplicate by `delivery_id`. The worker retries non-2xx responses with bounded backoff. Delivery is at least once and can arrive out of order after retries. Fetch the current API state when order matters. Handset SMS, dial jobs, and companion inbound SMS are included whenever a webhook target is configured.

## App .env (Plivo replacement)

Your product backend needs only these (not the gateway's own `HTTPPHONE_ADMIN_KEYS`):

```env
HTTPPHONE_API_BASE_URL=http://127.0.0.1:8000
HTTPPHONE_API_KEY=paste-secret-from-API-keys-page
HTTPPHONE_PROVIDER=handset
```

| Plivo | HTTPPhone |
| --- | --- |
| `PLIVO_AUTH_ID` + `PLIVO_AUTH_TOKEN` | `HTTPPHONE_API_KEY` |
| API host | `HTTPPHONE_API_BASE_URL` |
| `PLIVO_SMS_SOURCE` / powerpack | Paired phone (no source env) |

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
