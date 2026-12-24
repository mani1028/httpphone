# Bluetooth SIM calls with AI4Calling

## What works and what needs the physical test

The SIM stays in Android. A nearby Linux host with Bluetooth Classic and
HTTPPhone Voice Engine acts as a hands-free device, like a car kit. HTTPPhone Voice Engine hands two-way
call PCM to AI4Calling; HTTPPhone provides the developer API key, consent,
job log, and signed webhooks. The APK cannot handle Android cellular call
audio. The Bluetooth route does not need the APK to be open. Pairing an APK
to HTTPPhone for SMS is separate from pairing Android to Linux for calls.

This is an **outbound test route**, with a single configured Android phone,
a single published agent, one concurrent call, and up to 10 attempts per
hour. It does not answer incoming calls or fall back to the handset route.
The conversation defaults to **10 minutes after answer**. In AI4Calling,
open the published agent’s Details and set **Maximum call duration**
(1–10 minutes). Previously saved shorter limits still apply. The ringing
timeout and HTTPPhone request TTL are separate from talk time.
Test hardware compatibility before using it. Normal SIM charges and any
configured AI service charges apply. Use the HTTPPhone simulator for zero
carrier traffic and no AI usage.

## 1. Prepare your Bluetooth host and phone

1. Use a Linux machine near your Android phone. The adapter and the phone
   must support Bluetooth Classic HFP (headset call audio), not just BLE.
   The setup is for Linux with adapter access, not a macOS-only install.
2. Install BlueZ and HTTPPhone Voice Engine with the Bluetooth add-on `chan_mobile`
   and `app_audiosocket`. Module packaging and setup depend on the
   distribution. Verify versions and modules on your host:

   ```sh
   bluetoothctl show
   sudo asterisk -rx 'module show like chan_mobile'
   sudo asterisk -rx 'module show like app_audiosocket'
   ```

   If `chan_mobile` is missing, install a distribution package that provides
   it or build it with the HTTPPhone Voice Engine Bluetooth development dependencies.
   See the [HTTPPhone Voice Engine Mobile Channel requirements][mobile-requirements].
3. Verify manually that an approved phone can receive a SIM call from the
   Android phone. If dual-SIM, choose one default for calls on Android
   instead of “Ask every time”. Pair the Linux host and Android in
   `bluetoothctl`, confirming the same PIN on both devices. In Android
   Bluetooth settings enable **Phone calls** for that pairing. Turn off
   competing car/headset connections during the test.

   ```sh
   bluetoothctl
   power on
   agent on
   default-agent
   scan on
   pair <ANDROID_BLUETOOTH_MAC>
   trust <ANDROID_BLUETOOTH_MAC>
   scan off
   quit
   ```

   Open Android’s Bluetooth screen while discovering it. Only trust the
   intended test phone. HTTPPhone Voice Engine opens the HFP connection after its device
   config is loaded; a generic audio connection alone is not proof of HFP.
4. Copy the necessary entries from
   [HTTPPhone Voice Engine’s sample chan_mobile.conf][mobile-config] into the module’s
   active config (verify whether your installation uses `chan_mobile.conf`
   or `mobile.conf`). Set the adapter MAC, handset MAC, and HFP RFCOMM
   port reported for that phone. Use a device section name like
   `android_lab`. See `mobile search` and `mobile show devices` in the
   HTTPPhone Voice Engine CLI. Do not invent a device or RFCOMM port.
5. Point incoming calls on that Bluetooth device at a private context that
   only hangs up, not a public dialplan. For this outbound pilot, prefer
   a dedicated test SIM: the gateway may hang up incoming calls when paired.
   If you want personal inbound calls to remain untouched, do not pair
   your everyday number before validating the device behavior.

## 2. Connect the Linux services once

1. Run HTTPPhone, AI4Calling API, AI4Calling runtime, and HTTPPhone Voice Engine on the
   same Linux host/network namespace. Configure HTTPPhone Voice Engine HTTP/ARI on
   `127.0.0.1` only, with a dedicated write-capable account. Load the
   AI4Calling repo’s `deploy/sim-gateway/extensions_ai4_sim.conf` in the
   private dialplan. It opens AudioSocket on `127.0.0.1:9092` and limits
   call duration. Add the private incoming context used in step 1:

   ```ini
   [ai4-mobile-inbound-disabled]
   exten => s,1,Hangup()
   ```

   Do not route public SIP/PSTN traffic to these contexts. Confirm the
   `ai4-sim-out` dialplan and module are loaded. Keep the API’s
   `/api/internal/httpphone/` routes off the public reverse proxy.
2. Publish the agent in AI4Calling. Note the workspace UUID and agent UUID.
   Configure its speech/LLM keys, internal API URL, and runtime auth as in
   the AI4Calling setup. Add these API settings:

   ```dotenv
   TELECOM_MODE=live
   SIM_GATEWAY_TRANSPORT=bluetooth
   SIM_GATEWAY_TRUNK=android_lab
   SIM_GATEWAY_ORG_ID=<AI4Calling workspace UUID>
   SIM_GATEWAY_BRIDGE_AGENT_ID=<published agent UUID>
   SIM_GATEWAY_TEST_NUMBERS=<comma-separated approved numbers in E.164>
   SIM_GATEWAY_ARI_PORT=8088
   SIM_GATEWAY_ARI_USER=<loopback ARI account>
   SIM_GATEWAY_ARI_PASSWORD=<ARI password>
   SIM_GATEWAY_AUDIO_PORT=9092
   SIM_GATEWAY_BRIDGE_SECRET=<new random 32+ character service secret>
   AI_RUNTIME_SHARED_SECRET=<different strong runtime secret>
   ```

   Set `SIM_GATEWAY_AUDIO_PORT=9092` and the existing runtime secret
   in the AI runtime as well. Start the runtime with one instance, because
   the audio listener owns that local port. Do not reuse the API key,
   service secret, webhook secret, ARI password, or runtime secret.
3. In HTTPPhone, set the local AI4Calling API port (not the runtime port):

   ```dotenv
   HTTPPHONE_LIVE_WORKSPACE=<HTTPPhone workspace slug>
   HTTPPHONE_BLUETOOTH_AI_PORT=8000
   HTTPPHONE_BLUETOOTH_AI_SECRET=<the same SIM_GATEWAY_BRIDGE_SECRET>
   ```

   HTTPPhone and AI4Calling must use distinct listen ports. Restart after
   configuring the environment. Public HTTPPhone access should be HTTPS.

## 3. Integrate as a developer

1. In HTTPPhone, enable **Voice** for this workspace. In **API keys**,
   create an unbound key with **Send messages & calls** access. Store
   it on your backend, not in browser JavaScript or the APK.
2. In the portal, record **Voice** consent for the approved test recipient
   (or a workspace admin can use `PUT /v1/consent`). Consent and the
   server’s test-number allowlist are both required.
3. Set a unique request ID per planned call. Retry a lost API response
   with the **same** ID and request body. A new ID is a new call.

   ```sh
   curl --fail-with-body "$HTTPPHONE_API_BASE_URL/v1/calls" \
     -H "Authorization: Bearer $HTTPPHONE_API_KEY" \
     -H "Idempotency-Key: $HTTPPHONE_REQUEST_ID" \
     -H "Content-Type: application/json" \
     --data "{\"provider\":\"bluetooth\",\"recipient\":\"$HTTPPHONE_TEST_NUMBER\"}"
   ```

   Use an actual number you’ve been permitted to call. HTTP 202 means
   queued, not ringing. Check `GET /v1/activity/voice/<job-id>` with the
   same key, or open **Voice → Activity**. In the portal, **Voice → New
   call → Live → SIM + AI (Bluetooth)** is the equivalent. The configured
   agent is assigned server-side; no agent or cloud-provider credentials in the API request.
4. In **Webhooks**, save your callback URL and its own signing secret.
   HTTPPhone sends status events with the same job ID, provider
   `bluetooth`, and a unique `delivery_id`. Check
   `X-Connect-Signature` against HMAC-SHA256(secret, timestamp + "." +
   raw request body), reject stale timestamps, and deduplicate by
   `delivery_id` before doing work. Return 2xx promptly. The bridge
   reports accepted, audio connected, finished, or failed/unknown; it
   does not invent a network ringing or no-answer signal.
5. First call your own second phone. Verify SIM caller ID, AI disclosure,
   agent-to-recipient audio, then recipient-to-agent audio; next complete
   a sample booking, hang up, and verify the portal and webhook logs.
   Recheck with the screen locked, no answer, another outgoing call,
   and Bluetooth loss during the call. While the Bluetooth call route
   owns audio, leave Android’s dialer **Mute** and **Speaker** switches off.
   Do not enable unattended use until a disconnect test proves the
   handset does not continue on its own mic/speaker. If the radio link
   fails completely, software cannot guarantee sending a hangup to the handset.

## Listen live from HTTPPhone

The relay lets a workspace administrator listen to both the caller and the
agent in **Voice → Activity → Call details → Listen live**. It uses the
existing call ID to match audio to activity and does not save audio. Let
test participants know that someone may listen live.

1. Run HTTPPhone in the same network namespace as HTTPPhone Voice Engine and the AI4Calling
   runtime. Leave the runtime listening on `127.0.0.1:9092`. Configure HTTPPhone
   with `HTTPPHONE_CALL_AUDIO_PORT=9093` and
   `HTTPPHONE_CALL_AUDIO_UPSTREAM_PORT=9092` and restart the gateway.
2. Change the AudioSocket destination in HTTPPhone Voice Engine's `ai4-sim-out` dialplan from
   `127.0.0.1:9092` to `127.0.0.1:9093`, preserving its existing UUID argument.
   Reload the dialplan. Keep both TCP ports private and use the HTTPS portal to
   listen. If a reverse proxy buffers API responses, disable buffering for
   `/v1/calls/*/audio`.
3. Place an approved Bluetooth call and wait for **Answered** in the portal.
   Open call details and select **Listen live**. Check that you hear both sides.
   Stop listening while the call continues and rejoin to check the controls.

To remove the relay from the call path, restore `127.0.0.1:9092` in HTTPPhone Voice Engine
before stopping the HTTPPhone relay. The call still uses the published agent
assigned by the AI4Calling pilot.

To run the entire media path on a VPS without a computer beside the phone,
use a carrier-provisioned SIP route that delivers the call audio to HTTPPhone Voice Engine.
The carrier must authorize any number presented on outbound calls. Moving the
existing pilot to a SIP route requires testing HTTPPhone dispatch and UUID
correlation against that route before enabling portal listening. An Android
APK installed by a user cannot extract the required audio from their SIM call.

[mobile-requirements]: https://docs.asterisk.org/Configuration/Channel-Drivers/Mobile-Channel/Mobile-Channel-Requirements/
[mobile-config]: https://github.com/asterisk/asterisk/blob/master/configs/samples/chan_mobile.conf.sample
