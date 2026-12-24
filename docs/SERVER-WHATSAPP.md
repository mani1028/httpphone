# Server WhatsApp

## Send from HTTPPhone

Open **Settings → Workspace connections → WhatsApp messages** in the paired APK, or **Overview → WhatsApp** in the portal. Both open the workspace message history. Choose **Send WhatsApp**, select the test or live route, enter a recipient and message, and follow the request in Activity. The simulator exercises the queue without contacting a recipient. A live server send needs a configured sending account and recipient consent.

Configure one Meta business number and one optional linked testing account for the installation's `HTTPPHONE_LIVE_WORKSPACE`. Other workspaces keep their existing routes. The simulator is the default when a request omits the provider. Phone-bound keys cannot dispatch to a server account.

## Meta Cloud API

Set the live workspace, HTTPPHONE_DATA_KEY, HTTPPHONE_META_PHONE_ID, HTTPPHONE_META_TOKEN, HTTPPHONE_META_VERSION (the supported Graph API version configured for your app), HTTPPHONE_META_APP_SECRET and a random HTTPPHONE_META_VERIFY_TOKEN. Configure the WhatsApp messages webhook in Meta with the gateway's public HTTPS URL followed by `/callbacks/whatsapp/meta` and the same verification token. Subscribe the app to your business account. HTTPPhone verifies the raw request signature and matches the configured phone number ID.

Record permission using `PUT /v1/consent`. Submit a reply with the standard workspace authorization and idempotency headers.

```json
{"provider":"meta","recipient":"+12025550123","text":"Here is your requested update"}
```

For an image, add `"media":{"id":"123456789"}` with an image ID already uploaded to Meta. The text is its caption. This route sends free-form replies during the business account's eligible messaging window. For a business-initiated message, pass an approved text template, for example `"template":{"name":"order_update","language":"en_US","parameters":["1234"]}`, with the provider and recipient. Body parameters are positional strings. Buttons and media headers are outside this template adapter.

## Private linked-account engine

1. Build the pinned image with `sh deploy/openwa/build.sh`. This verifies the revision, applies the credential-encryption patch and builds upstream's Dockerfile.
2. Set `HTTPPHONE_OPENWA_URL=http://openwa:2785`, a strong HTTPPHONE_OPENWA_KEY, HTTPPHONE_PUBLIC_URL with your public HTTPS gateway address, HTTPPHONE_DATA_KEY, HTTPPHONE_LIVE_WORKSPACE and HTTPPHONE_OPENWA_WEBHOOK_SECRET (at least 32 characters). Generate a stable HTTPPHONE_SESSION_KEY with `openssl rand -hex 32`. Back up keys independently and protect the engine volume and backups.
3. Start with `docker compose -f compose.yaml -f compose.openwa.yaml up -d`. The optional container has no published port. It needs outbound access to WhatsApp and HTTPS access to the gateway callback. OpenWA uses its own metadata SQLite file in its volume. AES-GCM encrypts the Baileys authentication files. Keep the volume mounted at the same container path when restoring.
4. Sign in as workspace administrator. Open Connections → Linked testing account → Manage → Connect or reconnect → Show QR. Scan using WhatsApp Linked devices, then refresh. On the same phone, use a second display to show the QR. Logout ends the linked session.
5. Record recipient consent. Use the same WhatsApp send endpoint with provider `openwa`. For an image add `media` containing a base64 PNG or JPEG and `mimetype`. Limit the decoded image to 48 KiB. Include caption text.

Provider acceptance, sent, delivered, read and failed are distinct outcomes. An uncertain network outcome stays unknown to avoid duplicate sends. Signed incoming individual messages appear in Activity. A received STOP or UNSUBSCRIBE withdraws current WhatsApp service consent and marketing permission for that recipient. Unknown linked-device privacy IDs without a resolved phone number are skipped. The legacy paired-phone testing route is retained for existing clients pending live replacement verification.

The engine uses the Baileys WebSocket adapter. Upstream's stock image still includes Chromium dependencies. Use the private engine only with accounts authorized for testing.

[OpenWA source and licence](https://github.com/rmyndharis/OpenWA/tree/6a511b1ca911f40e4c12b5dfe523c1b5d2410b4f) · [Meta WhatsApp Cloud API](https://developers.facebook.com/docs/whatsapp/cloud-api/)
