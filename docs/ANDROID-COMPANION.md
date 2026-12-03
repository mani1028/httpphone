# HTTPPhone Android companion

## Role

Lightweight SIM gateway: pair once, keep the foreground service running, send/receive SMS and dial outbound calls for your workspace API.

## Capabilities

| Capability | Status |
| --- | --- |
| Pair with 8-digit code (6-digit codes from older gateways still work) | Working |
| Outbound SMS (multipart, SIM slot) | Implemented; verify on the target SIM and handset. |
| Inbound SMS → portal inbox + webhook `message.received` | Gateway tests passed; verify real inbound delivery on the target handset. |
| Outbound SIM dial and call state | Implemented; Android line activity is not proof the recipient answered. |
| Resume after reboot if the gateway was left running | Best effort. Confirm Online after reboot and start manually if Android blocks it. |
| WhatsApp from the phone's own account (testing only, needs the Accessibility service turned on) | Experimental, untested on a real phone. See [WHATSAPP-PHONE.md](WHATSAPP-PHONE.md) |
| Bidirectional cellular call audio / SIP on phone | Unsupported in the APK alone. Use a [web call](WEB-CALLS.md) or a [Linux Bluetooth bridge](BLUETOOTH-VOICE.md) for the SIM + AI pilot |

## Run and pair

Follow [README.md](../README.md) for the gateway, then:

```sh
cd mobile && npm install
export JAVA_HOME="$(/usr/libexec/java_home -v 17)"
export ANDROID_HOME="$HOME/Library/Android/sdk"
cd android && ./gradlew assembleDebug
"$ANDROID_HOME/platform-tools/adb" install -r app/build/outputs/apk/debug/app-debug.apk
```

For LAN testing use `.venv/bin/python scripts/run_local.py --lan YOUR_MAC_LAN_IP` and enter the printed HTTP origin in the debug APK.

1. Portal → **Connect phone** → pairing code.
2. App → enter the server and code, choose **SMS only**, **Calls only**, or the services you want (or keep the portal's selection), then tap **Pair phone**.
3. **Start gateway** and grant only the permissions needed by your enabled services, plus notifications. If the portal changes this phone's services, the app updates after it syncs.
4. Portal → **Webhooks** → HTTPS URL + secret.
5. Authorize a recipient, send via **SMS** with **Paired phone SIM**, or dial via **Voice**.

With the updated server, a Calls-only phone can hold its idle poll so a
new dial request wakes it without waiting for the next five-second check.
Older servers and mixed modes keep their usual polling. This improves
pickup of a queued job, not how fast a carrier rings the recipient.

Swiping HTTPPhone out of Recents closes the app screen, not the user-started foreground gateway on standard Android. Confirm the gateway notification and portal check-ins on each target handset. Stop in-app to disable the saved run preference. Android's Active apps Stop or Settings Force stop stops the gateway; open HTTPPhone and tap Start gateway to resume. Vendor battery settings and Doze can still affect unattended delivery.

## Bluetooth and internet setup

In voice-enabled workspaces, **Settings → Call connection** opens Android’s
Bluetooth or wireless settings. Pair the Linux bridge there and enable **Phone
calls** for that pairing. These buttons do not scan for devices, grant access,
verify the bridge, or change Android’s call audio themselves. Regular app
internet access was already enabled. See the [Bluetooth setup guide](BLUETOOTH-VOICE.md)
for the portal/API, webhook, and real-phone acceptance tests.

## Signed release build

`assembleDebug` is signed with the public Android debug key. Do not give that APK to other people. For a build you distribute:

```sh
keytool -genkeypair -v -keystore ~/httpphone-release.jks -alias httpphone -keyalg RSA -keysize 4096 -validity 10000
cp mobile/android/keystore.properties.example mobile/android/keystore.properties   # then fill it in
cd mobile/android && ./gradlew assembleRelease
$ANDROID_HOME/build-tools/*/apksigner verify --print-certs app/build/outputs/apk/release/app-release.apk
```

The same values can come from `HTTPPHONE_KEYSTORE_FILE`, `HTTPPHONE_KEYSTORE_PASSWORD`, `HTTPPHONE_KEYSTORE_ALIAS` and `HTTPPHONE_KEYSTORE_KEYPASSWORD` (for CI). `keystore.properties`, `*.jks` and `*.keystore` are git-ignored. A release build without them fails with instructions instead of falling back to the debug key.

Back up the keystore and its passwords somewhere safe and separate: Android only accepts an update signed with the same key, so losing it means every phone must uninstall and pair again. Raise `versionCode` in `mobile/android/app/build.gradle` for each release.

## Direct downloads

- **Local testing.** Start the gateway with `scripts/run_local.py`. If `mobile/android/app/build/outputs/apk/debug/app-debug.apk` exists, **Phones → Add phone** offers **Download test APK**. This option is enabled only by the local launcher by default.
- **Self-hosted portal.** From the project root, copy the verified release-signed APK to `frontend/public/downloads/HTTPPhone.apk`, then rebuild the frontend or Docker image. The portal serves the file directly from `/downloads/HTTPPhone.apk`.
- **Public landing page.** Attach the signed APK as `HTTPPhone.apk` to a public GitHub release, verify the direct asset URL while signed out, then set the `android-apk` meta tag in `index.html` to that exact tagged URL. Until then the website shows **View GitHub releases** and points testers to their self-hosted portal. **Open portal** takes users to the HTTPS gateway address they enter.
- **PhonePe Appstore.** Submit the signed Android build to [PhonePe’s Developer Console](https://developer.phonepeappstore.com/). After approval, set `HTTPPHONE_ANDROID_STORE_URL` on the gateway and `android-appstore` in `index.html` to the public HTTPPhone listing URL.
