# HTTPPhone call QA and latency

## Local benchmarks (Dec 3, 2026)

12 sequential runs per build/route on the development Mac with temporary
SQLite, in-process HTTP requests, and a simulated Bluetooth dialer. The fake
dialer reported completion after 60 ms. No carrier, Bluetooth radio, TLS
network, or paid speech service was involved. “Visible” means available from
the status API; a portal refresh or webhook receiver adds its own delay.

| Measurement | Before p50 / p95 | After p50 / p95 |
|---|---:|---:|
| HTTPPhone API queued response | 10.1 / 31.5 ms | 9.0 / 24.7 ms |
| API request start to simulated dial request | 18.8 / 35.1 ms | 13.6 / 27.6 ms |
| Simulated completion to status API visibility | 4,948 / 4,981 ms | 987 / 1,011 ms |
| Browser WebSocket join to first local echo PCM | 10.9 / 19.5 ms | 10.8 / 78.0 ms |

The deliberate improvement is status visibility. An optional worker wakes
on a fresh Bluetooth job, checks roughly every second while active and
slows down when idle. The short test made 24 bridge status requests across
12 updated calls versus 12 before. No status requests reached the bridge
when idle on either build. The increase while active is the tradeoff for
faster status updates. The browser tail was worse in this short run; the
browser audio path was unchanged. These samples do not establish p95
regressions or improvements for paths other than Bluetooth status polling.

Gateway process idle: **51.91 → 52.39 MiB RSS** and **0.84% → 0.74% of
one CPU core** during a short local sample. Treat the small differences
as noise. The test excludes the browser, phone, PostgreSQL, HTTPPhone Voice Engine, and
AI runtime. The local HTTPPhone Voice Engine-to-runtime codec represents about **32 kB/s**
of raw full-duplex PCM at 8 kHz × 16 bits, before framing. This is a wire
format calculation, not a measured cellular, Bluetooth, or Internet rate.

**Android 0.2.4, Calls-only on a Pixel 8 emulator:** 102.68, 105.21,
and 105.04 MiB PSS over 24.43 seconds screen-off with the gateway running.
The app used 0.53% of one emulated CPU core and made four gateway pulls.
These are current samples, not a RAM savings claim against an older or
physical phone. The two Android settings shortcuts opened successfully.
The ARM64 debug APK is 43.64 MiB. Built portal entry JS and CSS are about
116 kB gzip combined (download size, not browser RAM).

**Single-service modes:** SMS-only and Calls-only keep the shared heartbeat
and finish reporting jobs that already ran, but do not fetch disabled
jobs or refresh their local counters and diagnostics. They also hide the
unused app tabs. This reduces unnecessary work; no claim is made that
it removes the JavaScript runtime or cuts live-call battery use.

Reproduce the current route on a development machine:

```sh
PYTHONPATH=backend .venv/bin/python benchmarks/call_connection.py
```

## Talk-time checks

The published AI4Calling agent sets the connected conversation limit.
An agent without a saved limit gets 10 minutes. A saved shorter value
is not overwritten. The speech runtime uses this budget after the audio
connection; HTTPPhone Voice Engine has a separate ten-second shutdown grace. API request
TTL and network ringing time are not conversation time.

## Physical call release checklist

Use the intended Android phone and carrier, a Linux HFP bridge, and an
allowlisted second handset you control. No production callers until this
matrix passes. See [configuration](BLUETOOTH-VOICE.md).

1. Track each call with its job ID. Time API request, first recipient ring,
   recipient answer, first AI speech audible on the recipient, first reply
   to an utterance, and final portal/webhook status. Start with 10 calls,
   then run at least 30 for a useful tail-latency estimate. Separate cold
   runtime starts from warm calls; record phone, carrier, network and lock
   state for each.
2. Test normal answer, busy, no answer, remote hangup, unsupported device,
   invalid/opted-out destination, and a second call while the line is busy.
   Do not label missing audio as a verified no-answer without carrier evidence.
3. Repeat while Android is locked, after Recents swipe, after reboot with
   manual Bluetooth reconnection, and with a competing car/headset paired.
   Check which mic and speaker own the call. Do not assume an APK restart
   can fix a dropped hands-free channel.
4. Disconnect Bluetooth mid-call, restart the runtime, and cut network
   access to the speech service. Check both handsets for audio fallback,
   check portal/webhook status, and verify there is no duplicate dial.
   A total link loss may make it impossible to send a hangup to Android.
5. Measure Android PSS/CPU/pulls on both builds with matched foreground,
   screen-off idle and live-call windows. Collect at least 10 samples per
   state, plus HTTPPhone Voice Engine/AI runtime RSS, CPU, network and handset battery.
   Do not compare emulator RAM with physical-phone RAM as a regression.


## Calls-only pickup and portal refresh

A later local benchmark ran five scheduled arrivals (0.5, 1.5, 2.5, 3.5,
and 4.5 seconds after the start of an idle cycle). On the same local API,
request-to-handset-claim was **2,505 ms median / 4,504 ms max** with
legacy five-second polling, and **13 ms median / 17 ms max** with the
eligible Calls-only phone already waiting. This used an in-process HTTP
test fixture and did not dial a number. It measures queue pickup, not
first network ring, callee answer, Bluetooth bridge timing, or AI speech.

```sh
PYTHONPATH=backend .venv/bin/python benchmarks/handset_pickup.py
```

After warming up, an idle Calls-only Android can hold an authorized poll
for up to twelve seconds. A call submit or a channel change wakes eligible
phones; the server rechecks permissions, preferences, consent and queue
ownership before claiming a job. There is at most one waiting request per
phone, with an overall cap. A mixed-mode or older phone uses its ordinary
poll loop. Do not shorten the self-hosted proxy's upstream response timeout
below the long-poll duration and normal network overhead.

In an isolated Chrome check with one active call, the portal made one initial
list request and three detail requests. The open detail updated the row and
all polling for that call stopped on completion. Status-filtered lists still
refresh independently. The Android user-interface refresh timer also stops
while backgrounded; the gateway foreground service continues its own work.


On a Pixel 8 emulator with the 0.2.5 APK paired in Calls-only mode and
the screen off, the updated app made **3 pulls in 39 seconds**. Process
PSS was **61–64 MiB** across three samples and CPU was **0.87% of one
emulated core** in that window. These are current readings, not a
controlled comparison to the earlier emulator sample or a battery test.

## Sleeping workers and signed call notifications

The dispatch workers now wake on enqueue or the next scheduled job.
The webhook worker wakes after the event is committed to SQLite, not on
every idle second. Retry times remain on disk and are recovered on restart.
An idle fallback checks every 30 seconds for out-of-band changes and clock
jumps. Handset and browser expiry still run on their existing schedule but
do not reserve SQLite's writer when there is nothing to expire.

| Local measurement | Before | After |
|---|---:|---:|
| Idle database connections in 15 seconds | 66 | 6 |
| Idle write transactions in 15 seconds | 6 | 0 |
| Idle process CPU, percentage of one core | 1.29% | 0.08% |
| Call submit to signed **queued** webhook, median of 9 | 602 ms | 5.2 ms |
| Same webhook latency, maximum observed | 848 ms | 18.6 ms |

One isolated before/after Mac run, with no attached handset, active calls,
or real webhook server. CPU is a short sample, not a battery result. The
webhook timing ends at a mocked recipient and measures a **queued**
notification, not carrier ringing or answer. Reproduce with
`PYTHONPATH=backend .venv/bin/python benchmarks/worker_idle.py`.

HTTPPhone now behaves more like a hosted Voice API for enqueue and status
callbacks, but a real cloud-provider comparison still needs matched carrier tests:
use the same consenting destination, record first ring and
answer-to-first-speech, and keep cold and warm runs separate.
