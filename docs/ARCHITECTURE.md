# HTTPPhone architecture and release plan

The optional [Bluetooth SIM + AI pilot](BLUETOOTH-VOICE.md) keeps its dialer and media on a nearby Linux host: HTTPPhone owns the job and signed events; Asterisk owns the Android HFP connection; AI4Calling handles the speech. The Android APK does not route AI audio.

## Product

HTTPPhone provides one developer API and one React portal for SMS, voice, and experimental handset WhatsApp. A paired Android device sends and receives SIM SMS, dials calls, and reports status. The simulator tests request and webhook flows. Browser voice calls use the gateway's WebSocket connection and a separate voice agent.

## Architecture

```mermaid
flowchart TD
  Portal["React portal and developer API"] --> Gateway["FastAPI authorization and routing"]
  Gateway --> Queue["SQLite queue and events"]
  Queue --> Phone["Paired Android phone"]
  Queue --> Browser["Browser call"]
  Queue --> Simulator["Simulator"]
  Queue --> Hooks["Signed webhook worker"]
```

- **One gateway process.** FastAPI serves the API and compiled React assets. SQLite in WAL mode stores the queue, event history, credentials and recipient authorization. The single-process guard prevents a second local worker from recovering a job while the first dispatches it.
- **Separate I/O loops.** SMS, voice, reconciliation and webhook delivery run independently. HTTPX pools connections. Calls over a SIM and browser voice sessions use separate routes.
- **Explicit routing.** The request names the provider. Capability and workspace checks happen before dispatch. A live provider that times out may already have acted, so HTTPPhone records an unknown result and reconciles from provider status or callbacks. It never switches providers automatically.
- **Queue and event transaction.** An accepted request, initial event and live delivery record commit together. Requests carry an idempotency key scoped to the workspace. A repeated key returns the original request. A changed payload with that key produces HTTP 409.

## State and recovery

| State | Meaning |
| --- | --- |
| Queued | The gateway saved the job and can cancel it before a worker claims it. |
| Dispatching | A worker claimed the job and is attempting provider submission. |
| Provider accepted | The Android Local Server accepted the operation. A recipient may still have received nothing. |
| Sent or delivered | Android reported send or delivery. A carrier may omit delivery reports. |
| Ringing, answered or completed | The handset or browser session reported a call lifecycle event. A handset off-hook report can occur before an answer. |
| Unknown | The result is ambiguous. Android jobs reconcile by the submitted ID for 24 hours. |
| Failed, expired or cancelled | Provider rejection or failure, a passed dispatch deadline, or cancellation before execution. |

A crash while a job is dispatching changes it to unknown on startup. Android local server polling can reconcile ambiguous sends even when its reply was lost. If a live upstream submission is unavailable and its result remains unknown, check the device or provider history before initiating a new request. A pause or consent removal blocks jobs that have not been dispatched. A physical-device owner can independently stop the upstream Android service.

## Data and access

Operator keys are deployment secrets. Developer keys authenticate by hash and can be revoked. With `HTTPPHONE_DATA_KEY` set, creating or rotating a key saves an encrypted copy that a workspace administrator can reveal. Each reveal is audited. Read keys can view activity. Dispatch keys can additionally queue and cancel work. Administrator access is required for settings, consent, inbox and key creation. People sign in to the portal with a username and password (Argon2id) or a passkey (WebAuthn). The server keeps the session in SQLite and sends only an opaque `HttpOnly`, `SameSite=Strict` cookie. Every state-changing request needs the session's CSRF token and a same-origin `Origin`. Sessions expire after 7 idle / 30 total days and are revoked on logout or password change. A lost password is reset only from the server shell (`python -m httpphone.admin`). Access keys remain for servers and break-glass use, and an access-key sign-in is held in memory only. Use HTTPS for the public gateway and a trusted private network or tunnel for the native Android app.

The portal shows the text of each message and call for `HTTPPHONE_MESSAGE_TEXT_DAYS` (default 30; 0 clears it as soon as a job finishes). OTP codes are never stored. Media URLs are cleared upon terminal results. Inbound events expire after seven days, activity after 30 days, and media URLs after an hour. SQLite backups or stale filesystem pages can retain old values, so apply a backup retention policy and volume access controls. Retention is configurable (`HTTPPHONE_RETENTION_DAYS`, `HTTPPHONE_CONSENT_RETENTION_DAYS`), webhook secrets and message text can be encrypted at rest with `HTTPPHONE_DATA_KEY`, an audit log records administrative changes and an admin can erase one number's data; see [DEPLOYMENT.md](DEPLOYMENT.md). Audit export and browser identity federation belong to the hosted release. The callback destination is operator-configured and redirects are disabled. Restrict egress to approved integration networks on the hosted release.

## Delivery phases and acceptance gates

| Phase | Work | Acceptance |
| --- | --- | --- |
| 1. Local foundation | Portal, workspace setup, durable SMS and voice queue, activity, simulator, keys, consent, typed API | Automated SMS and voice flows pass from API through queue to events. Concurrent duplicates produce one job. |
| 2. Android SMS pilot | Connect the upstream native app, verify handset and SIM combinations, document signed callbacks and device permissions | Verify GSM-7, Telugu Unicode and multipart SMS, both SIM slots, incoming messages, delivery receipts, Doze, reboot, airplane mode and crash recovery on at least two devices. |
| 3. Browser voice | Exercise join links, the echo agent and optional AI audio | Verify the join deadline, hangup, bidirectional audio and interruption handling. |
| 4. Native and SIP expansion | Pin and fork the Apache Android app if a branded APK is needed. Add pairing, phone-scoped keys, health, owner pause and local persisted dispatch IDs. Pilot operator-approved Asterisk/PJSIP or Baresip for SIP. | Reproducible signed APK, API-to-phone tests during reconnects, authorized SIP trunk with call control and two-way media. Evaluate cellular-to-SIP only against a handset compatibility matrix. |
| 5. Hosted release | PostgreSQL migrations, transactional claims, worker ownership for device sessions, per-tenant provider routing, quotas, audit trails, secrets management and provider reconciliation | Restore a backup, run tenant and abuse-control tests, prove no repeated dispatch under a fault injection workload, and complete a 72-hour soak with alerts. |
| 6. Channel expansion | Add official WhatsApp Business integration through the provider boundary | Validate sender onboarding, approved templates, inbound callbacks, delivery and opt-out. |

### Current verification

Sixteen automated gateway tests passed using a temporary SQLite database and mocked external provider responses. The React build passed TypeScript checks. The compiled portal passed sign-in and both simulations against FastAPI in a DOM harness. Live browser rendering and physical carrier tests remain open. The HTML, CSS and JavaScript total approximately 77 KB gzip. A 150-request sequential in-process simulator run measured 5.14 ms p50 and 11.11 ms p95 with a durable SQLite write on the development Mac. These measurements exclude network, handset, carrier and agent time. Run it again with `PYTHONPATH=backend python benchmarks/local_ack.py`.

Verify physical handset delivery and public webhook routing before a live pilot.

### Performance and cost

Start the gateway alone on one small Linux host, with an initial planning envelope of 1–2 vCPU and 1–2 GB RAM. Measure real operating cost for the gateway, Android hardware/SIM, provider minutes, SIP and speech processing separately. No Rust service, cache server or broker is needed for this pilot.

| Metric | Target or comparison |
| --- | --- |
| Initial portal transfer | Under 150 KB gzip for HTML, CSS and JS. |
| Gateway acknowledgment | Under 50 ms p95 on the pilot machine at the declared load. |
| Online device dispatch | Under 100 ms p95 measured from server enqueue to device acceptance. |
| Additional gateway voice latency | Under 100 ms p95, measured independently from carrier and agent processing. |
| Android and server resource use | SMS-only APK at or below 8 MB where feasible, Android idle incremental PSS at or below 50 MB, one gateway process around 60–100 MB. |
| Relative dispatch speed | Compare HTTPPhone, httpSMS and SMS Gateway for Android under the same network, hardware, carrier and schedule. A 5× claim requires a measured ratio on a named metric. |

Use separate test runs for local submission, connected-device dispatch, carrier delivery, AI first audio and sustained latency. Record p50/p95/p99, resident memory, battery and sample size. Include failure and reconnect tests alongside nominal load. Carrier rates and capacity require operator validation.

## Upstream reuse and dependencies

| Component | Decision |
| --- | --- |
| [SMS Gateway for Android](https://github.com/capcom6/android-sms-gateway) | Use the Apache-2.0 app as an external integration. A future fork should pin a released commit, keep attribution and record its own reproducible build. |
| [httpSMS](https://github.com/NdoleStudio/httpsms) | Benchmark and study its API. Review license obligations before importing source. |
| [Asterisk](https://github.com/asterisk/asterisk) and [Baresip](https://github.com/baresip/baresip) | SIP candidates. Keep media-stack licensing, packaging, and supported carrier routes part of the provider evaluation. |
| [Android Voice SIP Agent](https://github.com/sparkcyf/android-voice-sip-agent) | Separate compatibility experiment. Review release-specific licensing and privileges before distribution. |
| [Android audio input](https://developer.android.com/media/platform/sharing-audio-input) | A normal native app cannot rely on access to both sides of a cellular call. Use an authorized SIP route for the standalone voice pilot. |

The repository includes no upstream APK or upstream Android, SIP or httpSMS source. It uses published interfaces.
