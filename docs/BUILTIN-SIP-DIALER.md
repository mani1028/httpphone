# HTTPPhone built-in SIP dialer (developer quickstart)

One Android app gives you SMS, handset dialing, and **two-way SIP voice testing** with the **HTTPPhone SIP dialer** built in. No root, no wireless debugging, no helper apps, and no per-minute cloud PSTN charges.

## The whole flow

```sh
./httpphone up       # gateway + portal + HTTPPhone Voice Engine (prints portal URL and SIP address)
./httpphone phone    # build + install the app (USB), or download it from the portal URL on the phone
./httpphone pair     # pairing code for the app
```

1. **Start** — `./httpphone up`. The banner shows the portal URL for your phone (`http://<LAN_IP>:8000`) and the SIP address (`<LAN_IP>:5060`). The LAN IP is detected automatically and the SIP credentials are sent to the paired phone for you.
2. **Install** — `./httpphone phone` builds the app, installs it on a USB-connected phone and also publishes it at `http://<LAN_IP>:8000/downloads/HTTPPhone.apk`.
3. **Pair** — `./httpphone pair`, then enter the portal URL + code in the app and tap **Connect & start gateway**.
4. **Test** — open the **Dialer** tab → **Allow microphone** → status shows **Registered**, then:
   - Dial `*43` (or `echo`) and tap **SIP Call** for a real two-way audio echo, or
   - tap **API Echo Test** (uses the allowlisted test number), or call it from your backend:

```sh
KEY=$(./httpphone key); BASE=$(./httpphone url)
curl -sS -X POST $BASE/v1/calls -H "Authorization: Bearer $KEY" \
  -H "Idempotency-Key: sip-echo-1" -H 'Content-Type: application/json' \
  -d '{"provider":"sim_sip","recipient":"+1YOUR_TEST_E164","agent":"echo","ttl":120}'
```

The Dialer tab rings; tap **Answer**, or switch on **Auto-answer API calls** for hands-free testing.

`./httpphone test` runs the automated check (SIP REGISTER → INVITE → two-way RTP audio → DTMF → BYE on localhost), verifies the running stack, and prints ready-to-paste `curl` commands.

## How it works

1. **HTTPPhone Gateway** serves the API and portal and talks to the **HTTPPhone Voice Engine** (a Docker container started by `./httpphone up`) for call control and audio.
2. **Auto-provisioned SIP.** When the paired phone polls `POST /v1/handset/pull`, the gateway pushes the SIP server, port, username, password and domain.
3. **Built-in dialer.** The app registers with the Voice Engine as `HTTPPhone-SIP/1.0` and carries G.711 audio over RTP to the phone's microphone and earpiece/speaker using standard Android `AudioRecord` / `AudioTrack` with echo cancellation and noise suppression.

## Custom SIP server

To test against your own SIP server, expand **SIP account settings** at the bottom of the **Dialer** tab and enter server/port/username/password. Tap **Use gateway** to go back to the auto-provisioned account.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `./httpphone status` says Voice Engine not running | Start Docker Desktop and run `./httpphone up` again |
| Dialer never shows **Registered** | Phone and computer must share Wi-Fi; check `./httpphone status` for the LAN IP and re-run `./httpphone up` if it changed |
| No audio | Allow the microphone in the Dialer tab; try `*43` before API calls |
| Logs | `./httpphone logs` |

> Experimental: a cellular-audio helper mode exists in Dialer settings. It is off by default and is not needed for the flow above.
