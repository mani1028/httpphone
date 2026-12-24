# AI voice on a VPS without a Linux computer at each site

Decide whether the recipient must answer an ordinary call, and whether the SIM must stay in Android. Those requirements change what hardware or paid service is needed.

| Requirement | Route | Status |
| --- | --- | --- |
| Talk to an agent from Android with only a VPS | HTTPS browser voice. Use HTTPPhone’s one-time call link, or AI4Calling Agent Lab → Browser voice for your own published agent. | Available. HTTPPhone Echo is keyless; HTTPPhone Assistant is separately configured and is not the AI4Calling agent. |
| Ring a phone number, no hardware near the user | A supported PSTN/SIP provider with a number that provider authorizes. | Carrier/provider approval and charges may apply. This does not use an arbitrary Android SIM as caller ID. |
| Ring a phone number using your own SIM, no local Linux computer | Single-channel carrier-compatible VoLTE-to-SIP appliance. Move the voice SIM into the appliance. It sends ordinary call audio to HTTPPhone Voice Engine on the VPS over a private connection. | AI4Calling has a SIP gateway pilot; the remote appliance deployment and carrier behavior need a hardware test. |
| Ring a phone number with the SIM staying in Android | A tested hands-free audio bridge within Bluetooth range. The bridge could be shipped as a preconfigured appliance so the user does not install Linux. | Current Bluetooth pilot uses a nearby Linux Bluetooth host. No tested plug-and-play appliance or remote connector is shipped. |
| Two-way SIP audio on a spare Android phone | The built-in HTTPPhone SIP dialer (see [BUILTIN-SIP-DIALER.md](BUILTIN-SIP-DIALER.md)). | Supported for development and testing. |

A regular Android APK can tell the phone to dial but cannot capture cellular call audio with the public APIs available to it. Do not market accessibility, default-dialer permissions, speakerphone feedback, root or a custom ROM as a universal workaround. [Android call-audio access](https://developer.android.com/media/platform/sharing-audio-input#voice-call).

## Try voice now with only Android and the VPS

1. Deploy behind HTTPS with WebSocket upgrades enabled. Set `HTTPPHONE_PUBLIC_URL` to the HTTPS portal address if you plan to text links. On an Android browser, open the HTTPS portal, not a Wi-Fi HTTP URL.
2. In HTTPPhone go to **Voice → Create web call**. Enter a test number for the activity record. Leave SMS invitations off for a no-carrier test. With no AI key configured, Echo repeats speech. To use the HTTPPhone Assistant, configure a server-side AI key (usage may cost money).
3. Select **Create link**, open the one-time link on Android before it expires, select **Join call**, then allow the microphone. Confirm two-way audio and the activity outcome. It is not a SIM call; no number rings. SMS invitations use the usual consent requirements.
4. To talk to a specific AI4Calling agent, open that agent’s **Agent Lab → Browser voice → Speak** on the HTTPS AI4Calling portal. Do not share the admin session with test recipients.

## Plan for a real SIM pilot without a customer-managed Linux host

1. Verify the appliance’s local carrier bands, VoLTE voice support, caller ID, and provider terms before choosing hardware. Use a dedicated test SIM; the gateway must support voice, not just mobile data. The [gateway vendor's product documentation](https://www.dinstar.com/voip/GSM-3G-LTE-gateway/) is a reference for this hardware category, not an endorsement.
2. Place AI4Calling, its speech runtime, and HTTPPhone Voice Engine on the VPS. Put only the supported gateway SIP/RTP endpoints on an authenticated private network. Keep ARI and AudioSocket loopback-only; don't expose them or internal bridge APIs publicly. Keep one permitted workspace, one test destination, and one active call until validated.
3. Use the AI4Calling **SIM gateway (pilot)** with the SIP transport to verify the media path first. Then add and test an explicit HTTPPhone SIP route if the HTTPPhone API key and signed webhooks must own the call. Do not label SIP calls as handset, Bluetooth, or web calls, and do not silently fall back to a paid route.
4. Verify on a consenting test destination: outbound SIM caller ID, answer-to-first-AI-audio and speech-to-reply timing, interruption, hangup from either end, and clean failure on disconnect or a busy line. Confirm a duplicate request does not dial twice and signed webhooks correlate to the right job. Do not enable public live traffic before these checks pass.

## HTTPPhone SIP dialer

Enable the foreground SIP dialer by setting `HTTPPHONE_SIP_WSS_URL` to your PBX WebSocket endpoint, such as `wss://pbx.example.com/ws`, and `HTTPPHONE_SIP_DOMAIN` to the SIP domain. Set `HTTPPHONE_LIVE_WORKSPACE` to the workspace using that PBX. Restart the backend. The portal permits a connection to the configured WSS origin.

1. Configure the HTTPPhone Voice Engine for WebRTC clients. Create a dedicated extension with a strong password, WebRTC media, and a restricted dialplan context. Provide a valid WSS certificate and make sure ICE/RTP can traverse the networks your users call from.
2. Open **Voice → SIP dialer** as a workspace admin on the HTTPS portal. Android users can open the same dialer from **Settings → Call connection**. Register with the SIP extension and its password. The browser uses those credentials for the PBX session.
3. Dial an internal extension first. For a local audio check, point an extension at HTTPPhone Voice Engine `Echo()` and confirm that the browser plays back what you say. Test incoming calls with a second extension while the dialer is open. The PBX owns call limits and logs for this route.
4. To reach an AI agent, point a separate PBX extension at your configured agent runtime and verify bidirectional audio. To reach regular telephone numbers, provision a carrier SIP trunk and permit only workspace-approved destinations in the PBX. HTTPPhone's existing Android SIM route still dials through Android Telecom.

### Existing SIM on a spare Android phone


Use the [Android SIM to agent setup](ANDROID-SIM-SIP.md) for HTTPPhone's outbound route, PBX settings, and first Echo call.
