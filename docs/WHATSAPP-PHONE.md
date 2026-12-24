# WhatsApp through the paired phone (testing only)

This sends WhatsApp messages from the WhatsApp account already signed in on your paired Android phone, the same way SMS goes out through the phone's SIM. It is **free** and meant **only for testing**. It is not the official WhatsApp Business API.

Do not use it for real customers. It drives the WhatsApp app's user interface, which breaks it: WhatsApp can change its screens at any time, and WhatsApp's terms do not allow automated messaging. Your number can be restricted or banned.

## How it works

1. The paired phone pulls jobs from the gateway with `channels: ["whatsapp"]` (`POST /v1/handset/pull`).
2. The phone opens `https://wa.me/<digits>?text=<message>` in WhatsApp and checks the prefilled message before pressing Send.
3. The phone confirms the message box is empty, then reports `sent`. If anything goes wrong it reports one of the reasons below.

The phone reports only what it can see on its screen. It does not get WhatsApp delivery or read receipts, so the gateway never marks these messages `delivered`. A `sent` result means "Send was pressed and WhatsApp accepted it on the phone", not "the recipient received it".

Only one WhatsApp job runs at a time. SMS and calls keep working while a WhatsApp job runs.

## Setup on the phone

1. Pair the phone as usual (Phone gateway in the portal).
2. Open WhatsApp on the phone and sign in to the account you want to test with.
3. In Android settings, open **Accessibility** and turn on **HTTPPhone WhatsApp automation**. Android will warn that the service can read screen content. That is required for the automation.
4. Start the HTTPPhone gateway. Exclude HTTPPhone from battery optimization and allow unrestricted background data if Android offers it.
5. HTTPPhone turns the screen on when a WhatsApp job is waiting, but **cannot unlock your PIN or fingerprint**. Use a short screen lock timeout, or keep the phone unlocked while testing.
6. Sign in to WhatsApp, verify the active account, and clear any WhatsApp App Lock prompt. For the first test, check the chat on the phone after sending.

## Sending

Portal: open **WhatsApp**, choose **Live** and the paired-phone route, select the phone, then send. The selected phone uses its existing WhatsApp login. Jobs wait for an awake, unlocked phone until their dispatch deadline.

API (same endpoint as the cloud route, a different provider):

```bash
curl -sS "$HTTPPHONE_API_BASE_URL/v1/messages" \
  -H "Authorization: Bearer $HTTPPHONE_API_KEY" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: $(uuidgen)" \
  -d '{"channel":"whatsapp","provider":"handset","recipient":"+919876543210","text":"Hello from the test phone"}'
```

Rules, enforced by the gateway:

- The phone must be paired (`409` otherwise).
- Text up to 1000 characters.
- Live WhatsApp service messages need recorded consent for channel `whatsapp` (`PUT /v1/consent`), like every other service message.
- Marketing campaigns still require marketing opt-in.

## WhatsApp OTP through the phone

Use `POST /v1/otp` with `"provider": "handset_whatsapp"`. The gateway creates the 6-digit code, the phone sends it as a WhatsApp message, and verification works the same as other OTP challenges (`POST /v1/otp/{id}/verify`). The code is never stored; it is derived from the challenge.

OTP messages skip the service consent check, because they are one-time login codes. Like every OTP, they still need a paired phone.

## Failure reasons

| Reason | Meaning |
| --- | --- |
| `whatsapp_missing` | WhatsApp is not installed on the phone |
| `whatsapp_access_off` | The HTTPPhone WhatsApp accessibility service is not turned on |
| `not_on_whatsapp` | WhatsApp reports the number is not on WhatsApp |
| `whatsapp_timeout` | The chat did not open, or the Send button was not found in time |
| `whatsapp_unconfirmed` | WhatsApp did not confirm the send. The message may already be in the chat. Check WhatsApp on the sending phone before retrying. |
| `whatsapp_screen_locked` | The screen turned off or locked after the job was claimed and before Send. Unlock the phone and try again. |

## Limitations and risks

- **Not full SMS parity on Android.** SMS uses the carrier API in the background. WhatsApp requires the display on, the lock screen cleared, and Accessibility automation because Meta does not offer a personal-account send API. The portal can queue jobs anytime; the phone claims them only when automation is ready and the screen is unlocked.
- Testing only. Not for production traffic, marketing, or customer messages.
- Depends on WhatsApp's screen layout (send button, compose field, and outgoing bubbles). After Send, newer WhatsApp builds sometimes remove the compose field instead of leaving it empty; the phone treats that as confirmation when the prefilled text is gone or the bubble appears. A WhatsApp update can still break it — the failure reasons above show when that happens.
- Not verified on a real phone with real WhatsApp in this repository's automated tests. The automated tests cover the gateway side (routing, consent, reporting, OTP) only.
- Account restriction or ban risk on the WhatsApp account you use.
- No delivery or read status. No inbound messages.
- HTTPPhone supports WhatsApp simulation and experimental handset sending. Use an official WhatsApp Business integration for production delivery.
