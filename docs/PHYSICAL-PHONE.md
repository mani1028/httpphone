# Connect a physical Android phone to HTTPPhone

## Primary path (Plivo replacement)

| Step | Action |
| --- | --- |
| 1 | Install the HTTPPhone companion on a phone with an active SIM. |
| 2 | In the portal, open **Phones → Add phone**. Name the phone and create its 8-digit code. The code works once and expires after 10 minutes. |
| 3 | Enter the server address and code in the app. The portal confirms the named phone. Grant the requested permissions and tap **Start gateway**, then wait for **Online**. |
| 4 | Keep the foreground service running — it polls every few seconds (`START_STICKY`). |
| 5 | Configure **Webhooks** with your website HTTPS URL. |
| 6 | Choose the sending phone in the portal. From your backend use `provider: "handset"` and the phone ID in `device`. |

SMS jobs are sent through the SIM. Inbound SMS on the same SIM is uploaded to the portal inbox and emitted as signed `message.received` webhooks. Voice jobs dial from the handset number. Android reports the line becoming active and the call ending. The active-line event does not confirm someone picked up. Starting the gateway saves your intent to run it; stopping or resetting pairing clears it. Settings → Bridge shows **Restart after reboot**. Android and vendor restrictions can still prevent restart: check for the gateway notification and **Online** after reboot, and open the app and tap **Start gateway** if needed.

## Optional routes

| Feature | When |
| --- | --- |
| Android Local Server (`provider: "android"`) | Existing SMS Gateway for Android on a private network |
| MSG91 | Approved cloud SMS / OTP templates |
| Plivo | Cloud voice or AI agent audio beyond simple dial |
| Simulator | Local tests with no carrier cost |

Local Server setup (credentials, inbox webhooks) remains documented under [INTEGRATIONS.md](INTEGRATIONS.md). Prefer the paired companion for the default product loop.

## Test on your Wi-Fi

Open a terminal in the project and run:

```sh
.venv/bin/python scripts/run_local.py --lan YOUR_MAC_LAN_IP
```

On the same Wi-Fi, use the printed server address in the Android debug build. After it shows **Online**, send one SMS, place one voice call, and send one WhatsApp message to a test number you control. For handset WhatsApp, first sign into WhatsApp and enable HTTPPhone's WhatsApp accessibility service in the Android app. See [WhatsApp handset setup](WHATSAPP-PHONE.md).

## Release build and device test matrix

Use a **release-signed** APK on real phones (see [ANDROID-COMPANION.md](ANDROID-COMPANION.md#signed-release-build)); a debug-signed build is for development only.

The emulator cannot reproduce carrier, radio or vendor battery behaviour. None of the rows below has been run on a physical device yet. Record the result, phone model and Android version for each before relying on the phone in production.

| # | Check | How | Expected | Result |
| --- | --- | --- | --- | --- |
| 1 | Single-SIM SMS delivery | Send to a number on another carrier | Status reaches `sent`, then `delivered` if the carrier reports it | not run |
| 2 | Dual SIM | Send with `sim_slot` 1 and 2 | Each leaves from the chosen SIM | not run |
| 3 | Long and non-Latin text | 300-character and Telugu / Hindi message | Arrives complete, multipart | not run |
| 4 | Reboot | Restart the phone with the gateway left running | Check whether gateway resumes and claims the next job; record any manual restart required on this model | not run |
| 5 | Battery saver / Doze | Enable battery saver, screen off 30 min, queue an SMS | Delivered within the poll window, or the job `expires` with a clear reason | not run |
| 6 | Vendor battery limits | Xiaomi, Oppo, Samsung: set the app to "unrestricted" | Gateway survives overnight | not run |
| 7 | No signal and airplane mode | Queue an SMS, disable radio, re-enable | Job fails with `radio_off` / `no_service`, never sends twice | not run |
| 8 | Sending limit | Set the website limit to 5, queue 12 | Phone paces itself, nothing is dropped, Android prompt not shown | not run |
| 9 | Inbound SMS | Reply to the phone | Appears in the inbox and as a signed webhook once | not run |
| 10 | Outbound call | Dial a test number and answer on the receiving phone | The phone rings and audio is two-way; the gateway reports line activity and end, not proof the recipient answered | not run |
| 11 | Network loss | Toggle Wi-Fi / mobile data during a pull | No duplicate send after reconnect | not run |
| 12 | Add a second phone | Pair each phone with its own code, then send a test to each | Both remain paired and each job goes only to the selected phone | not run |
| 13 | Clear Recents | Start the gateway, confirm Online, swipe HTTPPhone out of Recents, then wait one minute and test each enabled channel | Notification stays present and the portal stays Online; validate receipt on the other device | not run |
| 14 | Explicit stop | Stop in the app, then separately test Android's Active apps Stop or Settings Force stop | Phone goes Offline; reopen HTTPPhone and restart manually. Jobs already handed to a phone are not sent again automatically | not run |
| 15 | WhatsApp handset path | With a consenting test account, unlock the phone and enable the WhatsApp accessibility integration; send a test to a number you control | Verify arrival on the recipient; portal can only report that Send was observed, not delivery | not run |
