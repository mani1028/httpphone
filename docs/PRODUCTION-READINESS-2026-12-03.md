# HTTPPhone: production-readiness check, 3 December 2026

## End-user flow and architecture

The public landing page introduces the gateway. In the portal, sign in, open Phones → Add phone, name the phone, and use its one-time code in Android. Tap Start gateway and wait for Online before dispatching. Choose that specific phone for live SMS, ordinary SIM calls, and the experimental WhatsApp handset route. A never-started gateway now has distinct guidance from a previously online phone that stopped checking in. Test mode does not deliver to a real recipient.

The React portal and API talk to a single FastAPI gateway with a durable SQLite queue. The user-started Android foreground service claims jobs assigned to it and reports outcomes; the server sends signed webhooks. Queued jobs pinned to an offline phone wait until the deadline. A claimed job with no confirmation becomes Unknown instead of being reissued, to avoid duplicate SMS or calls. Legacy keys for already removed phones should be reviewed; future removals revoke bound keys and leave other keys alone.

One handset pull now uses one authenticated SQLite transaction instead of five connections. The public response, workspace permissions and at-most-once handoff are unchanged. Keep a single gateway process per SQLite database for this design; it is not a high-availability cluster.

## What changed on Android

Moved Start/Stop above the stats so a newly paired user can find it immediately. Removed the fresh foreground-service launch from the Recents dismissal callback and removed the exact-alarm watchdog. A user-started foreground service can stay active when the UI task is removed and Android can restart a sticky service after ordinary process death. An explicit stop is not the same as dismissing Recents. Reboot recovery is best effort when the saved run preference is enabled. See [physical-phone setup and matrix](PHYSICAL-PHONE.md).

## Verified

- Backend: 196 tests passed, including phone pairing, pinned jobs, simulated SMS/call/WhatsApp behavior and all three phone-removal routes revoking the matching API keys. Bandit passed after query cleanup, the redacted local secrets scan reported no leaks, and pip-audit reported no known vulnerabilities for the checked backend requirements.
- Portal: TypeScript and Vite builds passed. A fresh loopback gateway and Chrome at 390 px verified sign-in, named pairing, simulated handset check-in, transition to Online, and details. The marketing site had no horizontal overflow at 390 px and keyboard navigation worked for its API tabs.
- Android 14 (Pixel 8 emulator): paired through the app against an isolated FastAPI gateway. An actual Recents swipe removed the activity while leaving the existing foreground service and ongoing notification running. A synthetic inbound SMS then traversed the app, was acknowledged by the server (204), and appeared in the portal inbox API. The final signed debug APK was also installed: it retained pairing and showed Start/Stop above Today’s activity. The APK contains its JavaScript bundle. No physical SIM or WhatsApp jobs were sent.
- Release gate: BLOCKED. This desktop folder is not a Git checkout, so the configured gate cannot tie results to a source fingerprint. The individual results above do not replace a source-controlled review and release gate.

## Resource measurements

These are local development smoke measurements, not sizing guarantees. No live telephony or AI processing is included.

| Item | Observation |
| --- | --- |
| FastAPI process, Mac, isolated loopback | Roughly 24–39 MiB RSS across two short samples; ps showed 2.5–3.1% CPU in those samples. Not a sustained CPU benchmark. |
| Backend simulator acknowledgement | 150 sequential local ASGI requests: p50 4.30 ms, p95 11.98 ms; peak process RSS 131 MiB including the test harness. |
| Updated handset polling endpoint | 150 empty local ASGI polls: p50 2.48 ms, p95 3.84 ms; 151 database opens including background activity. |
| SQLite | Approximately 248 KiB for an isolated empty gateway database, excluding growing history, WAL and backups. |
| Portal initial JS and CSS | Approximately 117 KB gzip, excluding branding and other assets. |
| Landing HTML, CSS and JS | Approximately 23 KB gzip excluding images. |
| Poll cadence | One request approximately every 2 seconds at idle, at most 1,800 standard idle polls/hour before request time. The sample request plus response was 160 JSON bytes: about 6.9 MB/day at that theoretical idle cadence, excluding headers, TLS, retries, webhooks and traffic. |
| Android 14 emulator after Recents dismissal | About 86 MiB proportional RAM (114 MiB RSS); 0–0.5% CPU in seven brief idle samples. Debug APK: 63,614,510 bytes (60.7 MiB). These are emulator measurements, not hardware battery or thermal results. The enabled gateway holds a partial wake lock, so a real screen-off battery test still matters. |

## Release decision

Suitable for a controlled physical-phone pilot after the emulator stage, not signed off for production. On a phone with a test SIM: pair from the portal, start the gateway, wait for Online, swipe the app from Recents, wait one minute, then verify an SMS and an ordinary call at a test number you control. Test locked screen, battery saver, reboot, and Force stop separately. Test WhatsApp only with a consenting test account and the companion feature enabled; use an official provider route for production WhatsApp. A handset call does not prove someone answered and does not connect to an AI agent by itself.

Before launch: use a release-signed build, source-control and run the release checks, verify actual delivery and battery on target handsets, configure HTTPS and stored-data encryption, and test an off-server backup restore. Review Play Console SMS and foreground-service restrictions if distributing through Google Play. No production deploy, distribution, or provider purchase was made.

Debug APK: `mobile/android/app/build/outputs/apk/debug/app-debug.apk`. SHA-256: `55b19697dbe97400c911eebe8a3e8d2fbc29ecd0718621ea411eafc247227dfb`.
