# HTTPPhone QA report

This report records an earlier build. Its cloud-provider checks describe historical integrations that have been removed. See [the current integration guide](INTEGRATIONS.md) for supported routes.


**Test date** 1 December 2026  
**Build under test** Existing HTTPPhone workspace and the supplied ZIP  
**Decision** Pass for a local simulator demo. Hold carrier pilot and production deployment pending the P1 items and physical acceptance tests.

## Summary

- All **16 backend tests** passed.
- The compiled React portal passed its user journeys against the actual FastAPI application and SQLite in a DOM harness.
- An additional mocked Android UI run passed provider selection, device health, live confirmation, consent enforcement, SIM 2 dispatch and the inbox empty state.
- **120 of 120** simulator SMS jobs reached delivered during a burst with up to 12 concurrent request submitters. Each retained a distinct job ID. Activity remained isolated to the submitting workspace.
- The audit reproduced one credential lifecycle defect and confirmed that the voice adapter lacks recovery when provider callbacks are missing. The workspace source was left as tested.

## User-side coverage

| ID | Journey | Result | Evidence and acceptance |
| --- | --- | --- | --- |
| U01 | Login, invalid key, sign-out | Pass | The portal opened with a valid key, rejected a wrong key and returned to login on sign-out. |
| U02 | Role-specific navigation | Pass | A read-only key could view activity and could not open admin settings or submit jobs. The API independently enforced permissions. |
| U03 | Overview totals | Pass | The overview moved from zero to one simulated request after SMS submission. Totals come from the server. |
| U04 | SMS simulator | Pass | Telugu Unicode text submitted successfully. Activity and timeline showed Delivered. No carrier was used. |
| U05 | Lost acknowledgment and restart of the page flow | Pass within one sign-in session | The harness dropped the response after the server accepted it, navigated away and retried. Both attempts used one key and one job. Full reload behavior is in QA-03. |
| U06 | Search, filters and history | Pass with pagination limitation | Portal recipient search showed both matching and empty results. API tests covered recipient, provider and status filters and page offsets. See QA-05. |
| U07 | Voice simulator | Pass | The mock call traversed Ringing, Answered and Completed. Activity and timeline remained available while the service was paused. |
| U08 | Service settings | Pass | Saving a pause blocked new requests through the API and hid the compose form while preserving history. Worker tests covered expiry, revocation and pausing during agent setup. |
| U09 | Recipient authorization | Pass | The admin added, listed, edited and removed authorization. A live-mode mock rejected a request before authorization and accepted it afterward. |
| U10 | API keys | Pass with offboarding defect | Creation, one-time display, read-only login, explicit revocation and rejection of a revoked key passed. Removing a whole workspace did not revoke its previously issued keys. See QA-01. |
| U11 | Android live-mode UI | Pass with HTTP mock | The operator selected Android and SIM 2. Declining the confirmation sent no request. With consent and confirmation the mock accepted one message and the portal showed its timeline. |
| U12 | Device health and inbox | Pass with HTTP mock | Android readiness and empty inbox were visible. API tests covered failed health, invalid credentials, webhook signatures and duplicate events. |
| U13 | Plivo call controls | Pass with HTTP mock | Cancel-before-ringing and active-call hangup requests reached the documented mock endpoints. A terminal status still depends on a callback. See QA-02. |
| U14 | Accessibility and mobile layout | Partial | Reviewed form labels, status notices, focus handling, scrolling regions and compiled 360, 760 and 1120 px rules. Real layout, zoom, screen readers and touch gestures remain unverified. |
| U15 | Native React Native app | Outside tested build | The portal is responsive web. The Android transport is an upstream SMS app. The React Native operator app has no build or test artifact in this release. |

## Developer and operations coverage

| ID | Check | Result | Evidence |
| --- | --- | --- | --- |
| D01 | TypeScript and production build | Pass | Vite build completed. HTML, CSS and JS total about 77 KB gzip. |
| D02 | Entry points and package integrity | Pass | OpenAPI, health, portal, compiled assets and missing-asset behavior passed. The ZIP passed CRC checks and the app started in-process from a clean extraction using preinstalled Python dependencies. |
| D03 | API validation | Pass | Tested missing idempotency key, invalid phone, blank and overlength SMS, TTL bounds, invalid SIM slot/provider, unknown field and malformed filters. |
| D04 | Authentication and isolation | Pass for active workspaces | Anonymous requests returned 401. Read keys could not mutate settings or dispatch. Other workspaces could not see first-workspace data. Offboarding failed separately. |
| D05 | Durable dispatch and duplicate protection | Pass | Concurrent reuse of one idempotency key created one job. Interrupted dispatch became Unknown and was not resubmitted automatically. The Android adapter reconciled a timeout without resending. |
| D06 | Queue limits, expiry and cancellation | Pass | Rate limit returned 429. Queued jobs could be cancelled. An expired job did not delay the next eligible job. A second app process was refused access to the same queue database. |
| D07 | Provider contract checks | Pass with mocks | Android health, consent, delivery reconciliation and inbox behavior passed. Plivo agent URL validation, signed lifecycle callbacks and stop requests passed. |
| D08 | Webhook outbox | Pass with mocks | Retry after a failed receiver response retained a stable delivery ID. The signature verified and the payload omitted the recipient. |
| D09 | SQLite backup and retention | Pass with a fixture | Online backup restored with a successful integrity check and intact timeline. Terminal SMS body clearing and 30-day activity/event deletion passed. |
| D10 | Deployment | Partial | Compose parsed and Python dependency consistency passed. Docker daemon was unavailable, so neither an image build from fresh packages nor a container restart was verified. |
| D11 | Security readiness | Partial | API no-store and nosniff headers verified. Application HTML did not supply CSP, framing restrictions or a referrer policy. Production proxy headers, TLS, dependency advisories, credential rotation and recovery need staging verification. |
| D12 | Performance | Pass at low load, review at burst load | 150 sequential simulator requests measured 2.99 ms p50 and 6.14 ms p95. The 120-request burst measured 3.77 ms p50, 65.96 ms p95 and 198.39 ms max. |
| D13 | Hardware and live integrations | Blocked | The environment denied local server and ADB listeners. No handset, live telecom account, AI4Calling media endpoint, or production proxy was exercised. |

The timing measurements are from in-process ASGI on the development Mac using a temporary SQLite database. They exclude browser network, handset dispatch, carrier delivery and AI speech latency. The burst p95 exceeded the plan’s 50 ms planning target, so a production throughput claim needs a repeatable network benchmark on the intended host.

## Prioritized findings

| ID | Priority and evidence | Impact | Acceptance for closure |
| --- | --- | --- | --- |
| QA-01 | **P1 · Reproduced.** After removing a workspace from server configuration and reopening the same database, its previously issued read key still returned HTTP 200. | Decommissioning a workspace leaves issued credentials usable unless explicitly revoked. | All key scopes return 401 as soon as the workspace is inactive. Rotating an active workspace's administrator key preserves valid scoped keys unless explicitly revoked. |
| QA-02 | **P1 · Reproduced with a mock and confirmed in code.** A Plivo call stayed Provider accepted when the mock withheld callbacks. Voice has no reconciliation path. | The portal can display only the last known provider state. A user may queue a second call after losing confidence in the first. | Withhold a callback and recover a terminal outcome from provider status or mark it Unknown after a documented interval. Record the provider reason and never auto-redial ambiguous requests. |
| QA-03 | **P2 · Code review.** The portal holds retry keys in workspace component memory. Full reload, tab close or sign-out clears it. | A user who refreshes after a lost acknowledgment cannot retry using the original key from the portal. | Preserve safe retry references across reload or show a resume/reconcile flow keyed by a durable client request reference. Keep credentials and message text out of browser persistence. |
| QA-04 | **P2 · Measured.** The simulator burst reached 65.96 ms p95 against a 50 ms planning target. | Single-burst results are insufficient for sizing. Tail latency can rise while the queue and API both write to SQLite. | Publish sustained results at a specified request rate, concurrency, host and queue depth. Track p95 and error rate while a job worker is active. |
| QA-05 | **P2 · Code review.** History uses offset pagination on a live, newest-first list. | New rows can move the boundary between pages and repeat or skip activity during browsing. | Use a stable cursor or fixed snapshot. Verify with new writes between page refreshes. |
| QA-06 | **P2 · Application response inspected.** The portal lacks CSP, framing restrictions and a referrer policy at the application layer. Edge headers were outside this run. | Browser hardening depends on deployment configuration. | Verify actual production responses over HTTPS and include a restrictive policy with a compatible API documentation route. |
| QA-07 | **P2 · Code review and provider contract.** Voice maps busy, no answer, timeout and cancellation to Failed without storing the original reason. | Operators cannot determine whether to retry, correct a number, or investigate carrier issues from the portal alone. | Display a normalized reason without exposing raw provider secrets. Match signed callback or provider CDR evidence, including unanswered and busy cases. |
| QA-08 | **Release evidence gap.** A fresh install, physical layout and live provider call were not part of this run. | Screenshots, carrier compatibility and container build reproducibility remain unknown. | Complete the live and deployment matrix below with dates, device versions and observed outcomes. |

P1 blocks a live pilot. P2 requires an explicit decision and an owner before production. Plivo identifies the outcome using hangup information and recommends the CDR hangup cause for authoritative classification. [Plivo hangup causes](https://www.plivo.com/docs/voice/troubleshooting/hangup-causes) · [OWASP API Security Top 10](https://devguide.owasp.org/en/07-training-education/07-api-top-ten/)

## Test it now on your Mac

Run from the existing workspace in macOS Terminal. This creates a temporary QA database and prints a fresh administrator key. The server stays on loopback.

```sh
cd /Users/visys/Desktop/httpsvoice
npm --prefix frontend run build
PYTHONPATH=backend .venv/bin/python -m unittest discover -s backend/tests -v

qa_dir="$(mktemp -d /tmp/httpphone-manual-qa.XXXXXX)"
qa_key="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))')"
printf 'QA access key: %s\n' "$qa_key"
env -i HOME="$HOME" PATH="$PATH" PYTHONPATH=backend \
  HTTPPHONE_ADMIN_KEYS="{\"qa\":\"$qa_key\"}" HTTPPHONE_DB="$qa_dir/qa.sqlite3" \
  .venv/bin/python -m uvicorn httpphone.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

For a clean checkout, first create the Python 3.12 environment, install `backend/requirements.txt`, and run `npm --prefix frontend ci`.

1. Open [the portal](http://127.0.0.1:8000/). Try an invalid key, then sign in with the printed key.
2. Open **SMS**. Leave **Simulator** selected. Use `+12025550123` and enter `నమస్కారం`. Run the simulation, open its recipient row and check for **Delivered**.
3. Open **Voice**, use the same number with **Simulator**, and check for **Completed**.
4. Open **Settings**, pause Voice and save. Return to Voice and confirm the existing job remains visible while the compose form is hidden. Re-enable Voice afterward.
5. Add, edit and remove a test recipient authorization. Create a read-only API key, sign out and verify that the new key can see activity but cannot dispatch. Sign back in as admin and revoke it.
6. Open [Swagger](http://127.0.0.1:8000/docs), click **Authorize** and paste a dispatch or admin key. Submit a simulator job with a new idempotency key. Repeat it unchanged and verify the same job ID. Keep its key and change the SMS text. Expect HTTP 409.
7. Resize the browser to **320, 390, 768 and 1440 CSS pixels**, then test at 200% zoom. Check tab order, focus outlines, forms, activity scrolling, long recipient lists and navigation.

## Live acceptance matrix

| ID | Environment needed | Test and expected outcome |
| --- | --- | --- |
| L01 | Android phone and active SIM | Start the upstream service, run health check, send a consented ASCII and Telugu SMS, observe real delivery receipts and record dispatch-to-delivery latency. |
| L02 | Dual-SIM handset | Send one approved message on each SIM. Verify sender number and that an unavailable slot gets a clear status. |
| L03 | Android handset and reachable callback URL | Receive an inbound SMS, verify signature and inbox visibility, then toggle airplane mode and reboot. Confirm reconnect and no duplicate delivery after ambiguous timeouts. |
| L04 | Plivo account and public HTTPS | Test answered, busy, no answer, cancellation and hangup. Compare portal events to the provider CDR and capture callback delivery timestamps. |
| L05 | AI4Calling broker and media runtime | Place a consented agent call, verify two-way audio, caller interruption, correct disconnect and no duplicate sessions. Measure time to first agent speech. |
| L06 | Docker daemon, clean environment and TLS proxy | Build from dependency manifests, start container, restart with volume retained, restore a backup and verify the actual security headers and public callbacks. |
| L07 | Desktop Chrome/Safari and Android/iOS devices | Confirm responsive layout, keyboard, screen reader, zoom, slow network, page refresh, clipboard and accessibility for status updates. |
| L08 | Staging host with realistic data | Run A/B load tests on intended hardware. Measure sustained p95, queue delay, memory, CPU and failures. Stop a worker mid-dispatch and verify recovery without resubmission. |

Release readiness requires closing both P1 findings, recording evidence for the live flows being enabled, and obtaining acceptable staging latency and recovery results.
