# Third-party notices

HTTPPhone incorporates or was informed by the following open-source projects and libraries.
This file is an attribution aid, not legal advice. Verify licenses for your distribution model.

## Direct runtime / build dependencies

| Component | Typical license | Use in HTTPPhone |
| --- | --- | --- |
| FastAPI / Starlette / Uvicorn / Pydantic / HTTPX | MIT / BSD-3 | Backend API and HTTP client |
| React / React DOM / Vite / TypeScript | MIT | Developer portal |
| React Native / AndroidX / Kotlin stdlib | MIT / Apache-2.0 | Companion app shell and native modules |

Exact pinned versions live in `backend/requirements.txt`, `frontend/package-lock.json`, and `mobile/package-lock.json` / Gradle lock state. Generate an SBOM from those lockfiles before commercial redistribution.

## Design references (not vendored as whole projects)

| Project | Upstream | Relevance | Notes |
| --- | --- | --- | --- |
| [httpSMS](https://github.com/NdoleStudio/httpsms) | NdoleStudio | Pairing UX, HTTP SMS gateway patterns | Ideas only; not copied wholesale |
| [android-sms-gateway](https://github.com/capcom6/android-sms-gateway) | capcom6 / android-sms-gateway | Local Server SMS, multipart, webhooks | Optional integration via HTTP; Apache-2.0 client exists |
| [plivo-python](https://github.com/plivo/plivo-python) | Plivo | Cloud voice API shapes | HTTPPhone uses HTTPX against Plivo REST, not the full SDK tree |
| [baresip](https://github.com/baresip/baresip) / [Asterisk](https://github.com/asterisk/asterisk) | Community | Future SIP / media | **Not bundled.** Review GPL/AGPL obligations before embedding |
| [pipecat](https://github.com/pipecat-ai/pipecat) | Daily / Pipecat | AI media pipelines | Belongs with AI4Calling; keep out of SMS-only installs |
| [android-voice-sip-agent](https://github.com/sparkcyf/android-voice-sip-agent) | sparkcyf | Experimental SIM/SIP bridging | Experimental; validate license and Android limits before adoption |

## Known product constraints (not license issues)

- Stock Android apps generally cannot inject bidirectional cellular call audio.
- Companion inbound SMS requires `RECEIVE_SMS` and may be restricted by OEM / Play policy for distribution channels.
- Carrier and TRAI/DoT rules still apply to automated messaging and calling.

## Generating an SBOM

```sh
# Python (example)
pip install cyclonedx-bom
cyclonedx-py environment -o sbom-python.json

# Node portal
npx @cyclonedx/cyclonedx-npm --output-file sbom-frontend.json
```

Commit generated SBOM artifacts in release packaging when preparing a managed distribution.
