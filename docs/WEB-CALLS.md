# Web calls: real-time two-way voice over HTTPS

A **web call** lets a developer test a real-time voice conversation with an AI (or a simple echo agent) using only this gateway and a browser. You need the gateway and a browser. Audio moves over HTTPS/WSS between the caller's browser and a voice agent running in the gateway.

> It is **not** a phone call. The other person talks through a browser tab, not a phone number. A call to a real phone number still needs a carrier route (such as the paired handset for dialing), because a stock Android app cannot read or inject SIM call audio.

## Try it in two minutes

```sh
python scripts/run_local.py        # then open http://127.0.0.1:8000
```

1. Voice → **Create web call** → enter a test number (not dialed) → **Create link**.
2. In the call detail, press **Open call page** (or **Copy link** and open it on another device).
3. Press **Join call**, allow the microphone and speak. The default `echo` agent greets you, then repeats each thing you say.

Browsers only give microphone access to HTTPS pages and `localhost`. For a phone or another computer, use your TLS address (see `DEPLOYMENT.md`) and set `HTTPPHONE_PUBLIC_URL`.

## API

```bash
curl -X POST https://YOUR_HOST/v1/calls \
  -H "Authorization: Bearer $HTTPPHONE_API_KEY" \
  -H "Idempotency-Key: web-call-1" \
  -H "Content-Type: application/json" \
  -d '{"provider": "web", "recipient": "+12025550123", "agent": "echo", "invite": false}'
```

The `202` response is the normal job plus a `join_url`. Poll `GET /v1/activity/voice/{id}`; while the call is still joinable the same `join_url` is returned.

| Field | Meaning |
| --- | --- |
| `provider` | `web` |
| `recipient` | Who the call is for (E.164). Used for the log, rate limit and, with `invite`, the text message. |
| `agent` | `echo` (always available) or `assistant` (needs `HTTPPHONE_VOICE_AI_KEY`). Default: `assistant` if configured, else `echo`. |
| `invite` | `true` texts the link to `recipient` through the paired phone. Needs a paired phone and `HTTPPHONE_PUBLIC_URL`, and the recipient's SMS consent. |
| `ttl` | Seconds the link stays valid for joining (30–300, default 60). |

`GET /v1/status` reports `providers.web`, `web_agents` and `capabilities.web_invite`.

Job states: `queued` → `dispatching` → `ringing` (link ready) → `answered` (browser joined) → `completed`. `failed` means the link expired unjoined, the session was interrupted, or the caller sent too much audio. `POST /v1/calls/{id}/end` hangs up.

Every state change appears in the activity log timeline.

## Agents

* **`echo`**: needs no key. Plays a short greeting, detects speech, and plays back each utterance. Use it to test the pipe, latency and your own client.
* **`assistant`**: an OpenAI Realtime speech-to-speech session. Set `HTTPPHONE_VOICE_AI_KEY`; optionally `HTTPPHONE_VOICE_MODEL`, `HTTPPHONE_VOICE_VOICE` and `HTTPPHONE_VOICE_INSTRUCTIONS`. The key stays on the server. The model is given no tools. The caller's voice is sent to that provider while the call runs.

The `assistant` adapter is tested against a fake server that follows the documented message shapes. It has **not** been run against the live OpenAI API in this repository. Try one call with your key before relying on it.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `HTTPPHONE_WEB_CALLS` | `1` | Turn web calls on or off. |
| `HTTPPHONE_WEB_CALL_SECONDS` | `600` | Hard limit per call (30–3600). |
| `HTTPPHONE_WEB_CALL_MAX` | `5` | Calls at once on this gateway (1–100). |
| `HTTPPHONE_VOICE_AI_KEY` | empty | Enables the `assistant` agent. |
| `HTTPPHONE_VOICE_MODEL` / `_VOICE` / `_INSTRUCTIONS` | `gpt-realtime-2.1` / `marin` / empty | Assistant model, voice and system prompt (up to 4000 characters). |

Run uvicorn with a small WebSocket frame limit, as the Dockerfile and `scripts/run_local.py` do: `--ws-max-size 65536`. A WebSocket library must be installed (`websockets` is pinned in `backend/requirements.txt`).

## How the link is protected

* The link is `/call/<job id>.<signature>`. The signature is an HMAC of the job id with a secret stored in the database. It is never stored per link, so it cannot leak from a database read, and a forged id cannot be guessed.
* It can be **joined once**, only while the call is `ringing` and before it expires. Opening the page again, refreshing after joining, or a second person is refused.
* A wrong signature counts toward the bad-signature limit (20 per 5 minutes per address, then `429`).
* The audio socket only accepts a same-origin browser page, and requires HTTPS when `HTTPPHONE_REQUIRE_HTTPS` is on.
* Only `dispatch` and `admin` keys receive `join_url`. A `read` key cannot, and another workspace's job is a `404`.
* Per call: 16 KB frames, caller audio capped at about 2× real time, 20 s without audio ends the call, and a hard duration limit. Per gateway: `HTTPPHONE_WEB_CALL_MAX` concurrent calls.
* No audio and no transcript are stored. The log keeps only the job and its status events.

## Known limits

* Web calls use a browser link. Use the paired handset route for an ordinary call without AI, or see [VPS voice options](VPS-VOICE.md) for real calls with AI.
* If you send the link with `invite`, the text of that SMS contains the link and is visible to anyone who can read that SMS job (including a `read` key). Treat the link as a one-time secret and keep the TTL short.
* `invite` needs the recipient's SMS consent. A test call without `invite` does not.
* Sessions live in one process. A restart ends calls in progress; the gateway marks them `failed` within about 35 seconds.
* Audio is 16-bit mono PCM at 24 kHz both ways. There is no echo cancellation beyond the browser's own, so use headphones when testing the `assistant`.
* Measured end-to-end latency, behaviour on mobile browsers and the live OpenAI adapter are not yet tested on real devices.
