# HTTPPhone QA and mobile app plan

## Release verdict

The simulator is ready for a local product demo. A live pilot still needs a physical Android phone and SIM, approved recipients, Plivo credentials, a reachable HTTPS callback endpoint, and the AI4Calling session broker. Validate the browser layout in real desktop and mobile browsers before treating it as device-tested.

## End-user workflow audit

| Area | Verified behavior | Validation |
| --- | --- | --- |
| Sign-in and sign-out | Invalid keys show an error. Read keys can see activity. Administrators can open Settings and API keys. Revoked keys fail authentication. | React DOM with FastAPI, plus backend tests |
| Overview | SMS and Voice totals for the last 24 hours show live and simulated jobs separately. A paused service remains accessible. | React DOM with FastAPI, plus backend tests |
| SMS | Unicode SMS passes through the simulator. Filters search across stored activity by recipient, status and provider. A retry after a lost acknowledgment uses the original request key even after navigating away in the same sign-in session. | React DOM with FastAPI, plus queue and mocked Android tests |
| Voice | Simulation shows its call lifecycle. An operator can request cancellation before ringing or end a call with an active Plivo UUID. Active jobs refresh while the page is visible. | React DOM with FastAPI for simulator, mocked Plivo tests for call controls |
| Pause and deadlines | Pausing blocks new dispatch while leaving activity and call controls visible. Pausing during AI session setup stops the call before dialing. Expired requests do not delay the next eligible queue item. | React DOM with FastAPI, plus backend tests |
| Recipient authorization | An administrator can add, list, edit, or remove authorization for SMS or Voice. A different workspace cannot see it. | React DOM with FastAPI, plus backend tests |
| API keys | Admins can issue and revoke keys. The secret is displayed once and can be selected for manual copy. Read keys cannot dispatch. | React DOM with FastAPI, plus backend tests |
| Android integration | The health check distinguishes an upstream failure from an unavailable server or credentials error. Signed inbox retries do not duplicate incoming events. | Mocked Android API and callback tests |
| Webhook delivery | Status payloads are signed, omit recipient details, and retry with a stable delivery ID. | Backend HTTP mocks |
| Responsive portal | Sidebar on desktop. Stacked cards, wrapping navigation, touch-sized actions and independently scrolling activity on narrow screens. | Compiled stylesheet checked for breakpoints. Pixel layout and touch were outside the DOM harness. |

The 16-test backend suite also covers restart recovery, tenant isolation, concurrent duplicate submissions, rate limits, signature checks and agent media host validation. No live calls or SMS were sent. Loopback binding was denied in the execution environment, so the UI used jsdom with the actual FastAPI app and a temporary SQLite database. A production browser run should include keyboard-only and screen-reader use, viewport widths of 320, 390, 768 and 1440 pixels, high zoom, visible focus and form behavior on Safari and Chrome.

## React Native app

The current portal uses **React and TypeScript**. The current Android gateway uses the upstream **SMS Gateway for Android** app. This update ships no new APK or iOS build.

| Surface | Recommended implementation | Layout and user tasks |
| --- | --- | --- |
| Desktop and mobile browser | Keep the responsive React portal | Desktop navigation and history table. Narrow screens use stacked controls, compact navigation and scrollable activity. |
| Android and iOS operator app | Expo and React Native with the same FastAPI API and shared TypeScript contracts | Bottom tabs for Overview, SMS, Voice, and Settings. Use lists on phones, wider cards and detail panes on tablets. Support operator jobs, authorization, provider status, and active call controls. |
| Android SIM gateway | Keep the upstream app as the initial transport. Build a separate Kotlin integration if branding or managed setup is required. | Pair the device, grant Android permissions, choose dual SIM, monitor service health and recover after device or network restarts. |
| iOS operator app | Use the server API with approved Android or cloud providers | Apple’s SMS composer is interactive and requires user action. iOS remains an operator client for unattended gateway jobs. |

An Expo universal UI with React Native Web is an option if a single screen codebase becomes a priority. For this project, sharing the API client and type contracts offers reuse while preserving the web portal’s existing tables, forms and keyboard behavior.

Mobile release steps

1. Add an Expo development build, safe-area layouts and platform-specific credential storage. Move the web API contract types to a platform-neutral module.
2. Port the operator flows, test them against the simulator, and add app resume refresh and handling for connection changes.
3. Test real Android and iOS devices in portrait and landscape with large text, slow networks, and revoked keys.
4. Test the Android gateway separately over a real carrier, including dual SIM, Unicode SMS, delivery status, airplane mode, reboot and signed inbound events.
5. Validate Plivo call states and two-way audio with Lakshmi or another AI4Calling agent. Run standalone SIP and PostgreSQL hosting as separate release milestones.

[Expo Web](https://docs.expo.dev/workflow/web/) · [React Native platform-specific code](https://reactnative.dev/docs/platform-specific-code) · [Apple Message UI](https://developer.apple.com/documentation/messageui/mfmessagecomposeviewcontroller) · [SMSGate health checks](https://docs.sms-gate.app/features/health/)

## Rerun

```sh
npm --prefix frontend run build
PYTHONPATH=backend .venv/bin/python -m unittest discover -s backend/tests -v
docker compose config --no-interpolate --no-env-resolution
```
