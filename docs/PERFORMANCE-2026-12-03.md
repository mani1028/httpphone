# HTTPPhone performance audit · 3 December 2026

## What changed

- **Android 0.2.3:** One polling loop now handles the steady heartbeat and the active backlog. It polls every 2 seconds while checking for work, drops to every 5 seconds after three empty requests, and waits 5–15 seconds between failed connection attempts. After taking a job it checks again after 500 ms. This keeps idle work lighter without changing the gateway’s permission or retry rules. A new job arriving during a steady idle period may wait up to about 3 seconds longer than with the 2-second interval, before network and OS delays. The foreground service and wake lock were deliberately kept for locked-screen reliability.
- **Backend:** Empty handset polls take a consistent SQLite read snapshot. Actual heartbeat writes (at most about every 15s), job claims, consent checks, and status transitions still use the existing durable write transaction. Cloud workers check for eligible work without reserving SQLite’s single writer; if work appears, they re-read under the write lock. No schema change.
- **Portal:** Home no longer downloads the Integrate, OTP, or Campaigns JavaScript on first load. Chrome verified those chunks only loaded when opened.

## Measured on the development Mac

| Workload | Before | After |
| --- | ---: | ---: |
| Initial portal JS, measured gzip level 9 | 104.50 KiB | 100.30 KiB |
| Initial portal JS + CSS, same gzip method | 116.78 KiB | 112.57 KiB |
| Empty handset pulls taking a SQLite writer, 2,000 calls inside heartbeat window | 2,000 | 0 |
| Empty cloud SMS checks taking a SQLite writer, 2,000 calls | 2,000 | 0 |
| Android ARM64 debug APK | 42.45 MiB | 42.45 MiB |
| Idle FastAPI process RSS, 20-second sample | 123.4 MiB | 119.1 MiB |
| Idle FastAPI CPU, as a percentage of one Mac core | 1.15% | 0.95% |

The optimized debug APK contains 34.82 MiB of native libraries (about 82% of the package), including 22.95 MiB for React Native and 3.83 MiB for Hermes. Redesigning screens or trimming JS will not materially shrink this build. Measure a properly signed release separately before deciding whether native UI is worth the rewrite.

The FastAPI figures are short, local single-process samples with an empty database and no providers, not a production sizing limit.

Single-run, in-process database timing (not Internet latency): handset p50 1.44 → 1.42 ms and p95 3.90 → 4.65 ms. Empty cloud checks p50 1.19 → 1.20 ms and p95 4.68 → 2.39 ms. The result to rely on is reduced write-lock pressure, not a claim that every request is faster. The optional portal chunks still download when opened.

Repeat the SQLite benchmark using `PYTHONPATH=backend .venv/bin/python benchmarks/idle_gateway.py`. It uses a temporary database, does not start a server, and sends nothing. Run once at each source version under similar host load.

## Android runtime: screen off on a Pixel 8 emulator

Both signed APKs ran their native foreground service against a temporary gateway. Each sample was 25 seconds after warm-up. Pairing was provisioned through a test harness using valid local test credentials, so this is a gateway runtime test, not a measurement of the pairing UI.

| Metric | 0.2.2 | 0.2.3 |
| --- | ---: | ---: |
| Empty polls in 25 seconds | 12 | 5 (58% fewer) |
| Average CPU, as a percentage of one emulator CPU core | 0.68% | 0.28% |
| Android app PSS, average of two snapshots | 68.2 MiB | 82.5 MiB |

A synthetic incoming SMS reached the gateway inbox with the optimized APK. The measured improvement is idle requests and CPU, not Android memory: the new build had higher PSS in this short run. Repeat on a physical phone before attributing the memory change to the code or claiming battery savings.

## Verification and limits

- 210 backend tests passed, including read-only idle polls while another connection holds the writer and concurrent handset pulls claiming one job only once.
- Portal TypeScript/Vite build and cold-load Chrome checks passed. The formal project gate remains blocked because the Desktop folder is not a functioning Git checkout.
- Android debug build signed successfully. No carrier traffic, real calls, WhatsApp messages, production deployment, or paid provider activity was authorized or attempted.
- Do not use emulator readings to estimate daily battery life. A physical handset test needs the exact phone model, an active SIM, at least a 30-minute controlled idle run, and a screen-off test for outgoing SMS, calls, and background recovery. The gateway still holds a partial wake lock, so a lower poll rate does not directly translate to a fixed battery saving.


## Second pass: remove unused code and duplicate database work

- Removed the unused portal QR package and typings, which pruned 32 installed packages and **5.3 MiB** from local portal dependencies. This is a build/development disk saving, not an APK or browser RAM saving. Pairing still uses the existing numeric code. Removed obsolete Integrate styles and unused TypeScript code; enabled compiler checks for unused imports and arguments.
- The webhook worker now checks both queues in one read when idle. In 500 empty ticks it opened **500 connections instead of 1,000** and took **no write locks instead of 1,000**. In this in-process run, median tick time fell from 1.20 ms to 0.61 ms. A ready webhook still uses the existing send, signature, and retry paths.
- Android activity history now reads the latest status details in the page query. A page of 25 items took **3 SELECT statements instead of 28**, including the auth and count reads. The measured median moved from 0.82 ms to 0.76 ms. Masking, per-device scope, and pagination are unchanged. This change runs on the gateway, so the 0.2.3 APK does not need to be replaced.
- Added the existing branding assets to the Docker build inputs. They were verified through the local portal; the Docker image itself was not built because the Docker daemon was off.
- All **212 backend tests** and the portal production build passed. Chrome re-ran the nine simulator examples. The formal Git-based project gate remains blocked in the Desktop folder.

## RAM pass: lean gateway startup

In three fresh, isolated runs on the Mac with encrypted storage enabled and no provider configured, median gateway RSS at readiness went from **127.84 MiB to 61.11 MiB** (about **52% lower**). The median process high-water mark was **127.83 MiB → 61.09 MiB**. These are startup measurements, not the RAM of an already busy server. Repeat with `PYTHONPATH=backend .venv/bin/python benchmarks/startup_memory.py`.

- Remove the startup-only Argon2 calculation by storing an encoded dummy hash used only to keep unknown-account verification comparable. Argon2id password parameters are unchanged (64 MiB per default password operation). Only one password operation runs at a time; overlapping attempts receive a retryable 503 and do not count as wrong credentials.
- Create the outbound HTTP client only when a live Android Local Server request or webhook needs it, not for handset-only or simulator startup. The server closes the client on shutdown.
- Encrypt existing plaintext in groups of 128 rows inside the same transaction, rather than loading an entire table into Python. Existing values and keys remain valid.
- These are gateway changes. They do not reduce Android or browser RAM and do not require a new APK.
