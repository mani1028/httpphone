# Developer integration roadmap

HTTPPhone is the API your application calls. A simulator, Android handset, or cloud provider runs the job behind that API. HTTPPhone is free to self-host; carrier plans and cloud providers have their own costs and requirements.

## Start with what works now

1. Run a local gateway (for example, `docker compose up --build -d` after configuring the server). In **API keys**, create an app key with the minimum scope it needs. Keep it in your backend, not in React or an Android APK.
2. Point your backend to your gateway URL. Use `provider: "simulator"` for local SMS, WhatsApp and call tests. No SIM, vendor account, or carrier delivery. Develop against the same job IDs, status screens and webhook format you will use later.
3. Choose one live route for each feature. A provider choice depends on the channel and purpose, not only on which credentials you have. Configure credentials on the gateway server, then select the matching provider in your backend request. Use a separate gateway or workspace and keys for live traffic.
4. For an authorized handset test, use **Home → Add phone**, complete pairing on Android and enable only the required channels. Use `provider: "handset"` and supply the device ID when the sender must be a specific phone.
5. Subscribe your backend to signed gateway events, deduplicate deliveries, and treat HTTP 202 as queued, not delivered. Keep an idempotency key stable for each logical send. Use separate keys and settings for OTP, campaigns and ordinary dispatch where applicable.

| Need | Available now | Proposed next |
| --- | --- | --- |
| SMS | Simulator, paired Android, Android Local Server, MSG91 cloud | Add Plivo SMS only if users need it; not implemented today |
| Voice | Simulator, paired Android dial, Plivo cloud, browser calls | Keep AI agents and IVR behind routes that can provide them; Android dial is not a voice-media provider |
| WhatsApp | Simulator and MSG91 cloud; handset UI automation is experimental | Official Meta Cloud API adapter, then another provider only when justified. Not a way around platform requirements |
| New provider or shell app | Call HTTPPhone with curl from Bash; Bash is not a delivery route | Provider adapter with a declared capability set and provider-specific configuration |

Example request from the developer's backend or Bash, with a synthetic destination:

```sh
curl -fsS "$HTTPPHONE_API_BASE_URL/v1/messages" \
  -H "Authorization: Bearer $HTTPPHONE_API_KEY" \
  -H "Idempotency-Key: dev-sms-001" \
  -H "Content-Type: application/json" \
  -d '{"channel":"sms","provider":"simulator","recipient":"+12025550123","text":"Integration smoke test"}'
```

Use a new idempotency key for a new logical job. See the gateway's `/docs` for `POST /v1/calls`, OTP and campaign requests. A WhatsApp service message, authentication code and marketing template are different capabilities; changing a provider does not make a plain-text message an approved template.

## Implementation order

1. **One quickstart.** Show **Integrate → Test without a phone**. Generate snippets for curl, Python and Node from the existing OpenAPI contract, with simulator selected. Add a local webhook receiver and deterministic success/failure examples. Acceptance: a fresh checkout can test SMS, voice and WhatsApp without a SIM or cloud credentials.
2. **Server-side route profiles.** Add per-workspace names such as `sms.transactional`, `voice.outbound` and `whatsapp.otp`. Resolve the route before queuing and pin the chosen provider and sender on the job. Roll out additively; existing explicit `provider` requests remain valid. Admins can inspect supported capabilities and check credentials without sending anything. Store secrets server-side and never expose values via logs or portal reads. Acceptance: the same application request works in dev and staging with different server-side profiles, and missing capabilities fail before dispatch.
3. **Add adapters when needed.** Keep provider capabilities, sending, callback verification and status mapping behind a narrow adapter contract. Implement direct Meta WhatsApp first; map logical template names to the provider's real names and locales. Validate purpose, sender and template before dispatch. Keep approved test recipients and live production credentials separate. A cloud WhatsApp route does not need an unlocked handset. Acceptance: provider mock tests plus a consented live test on approved test credentials. Do not claim support until both are done.
4. **Reliability before fallback.** Make jobs auditable by route, provider and event. Verify callback signatures and reject cross-workspace events. Handle replay and out-of-order statuses. Never silently retry through another route after the first provider accepted the job or its outcome is unknown; that can send twice. Start with an explicit manual route switch. Only add automatic fallback for a proven pre-dispatch failure and a route with the same capability, authorization and consent. Test rate limits, expiry, paused channels and duplicate callbacks.

Provider references: [Plivo Voice](https://www.plivo.com/docs/voice/api/overview), [Meta WhatsApp](https://developers.facebook.com/documentation/business-messaging/whatsapp/overview), [MSG91 WhatsApp templates](https://docs.msg91.com/en/whatsapp/template-bulk).

