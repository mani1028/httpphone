# HTTPPhone — Master Architecture & Implementation Plan

*Updated: Dec 23, 2026*

## Product Direction (Simplified Single-App Developer Gateway)

HTTPPhone is a self-hosted, low-cost developer alternative to cloud SMS/Voice APIs for development and testing delivered through a **single Android application + self-hosted HTTP gateway**:

1. **SIM-based SMS Gateway (Production-ready)**
   - Outbound & inbound SMS via `POST /v1/messages` and `GET /v1/inbox` using the phone's SIM.
   - Workspace-scoped idempotency (`409` on payload mismatch), honest job state machine (`unknown` / `reconcile`), rate-limiting, and multi-phone roster support.
2. **Built-in Custom SIP Dialer in the HTTPPhone Android App (Primary Two-Way Voice Path)**
   - Pure-Kotlin RFC 3261 SIP + RTP (G.711 PCMU/PCMA, RFC 2833 DTMF, 8 kHz PCM16) engine built directly into the HTTPPhone Android app (`SipDialerEngine.kt` + `SipDialerUI.js`).
   - Wired to standard Android `AudioRecord` / `AudioTrack` with hardware AEC/NS — **zero root, zero wireless ADB debugging, no helper apps**.
   - Auto-provisioned from `POST /v1/handset/pull` (`sim_sip_bridge`) with optional manual SIP PBX override in the **Dialer** tab.
   - Supports both **API-triggered calls** (`POST /v1/calls` with `provider: "sim_sip"` → HTTPPhone Voice Engine ARI + AudioSocket → `echo` / AI `assistant` agent → rings into the in-app Dialer, with optional **Auto-answer**) and **direct SIP dialing** (e.g., `*43` / `echo` local HTTPPhone Voice Engine test extensions).
   - See [BUILTIN-SIP-DIALER.md](BUILTIN-SIP-DIALER.md) for the developer quickstart (`./httpphone up` → `./httpphone phone` → pair → test).
3. **Handset Dial-Only & Web Calls (Secondary Supported Paths)**
   - `provider: "handset"`: initiates a normal SIM call (no server audio stream).
   - `provider: "web"`: browser-based single-use HMAC call links to `echo` or AI `assistant` agents.
4. **Optional / Experimental Paths (Not Required for Core Flow)**
   - Experimental cellular-audio helper mode (off by default; opt-in only in Dialer settings).
   - Bluetooth HFP voice bridge.
   - Handset WhatsApp Accessibility automation (Meta Cloud API / OpenWA recommended for production).

---

## Architecture Overview

```
Developer App / Portal
   │  POST /v1/messages   (SMS via SIM)
   │  POST /v1/calls      (provider: "sim_sip" | "handset" | "web")
   ▼
HTTPPhone Gateway (FastAPI + SQLite + AudioSocket)
   ├──► /v1/handset/pull ──► HTTPPhone Android App (Single APK)
   │                           ├── SIM SMS + Handset Dial (PhoneService)
   │                           └── Built-in SIP Dialer (SipDialerEngine + Dialer tab)
   │                                 ▲  UDP SIP + RTP (G.711, HTTPPhone-SIP/1.0)
   └──► HTTPPhone Voice Engine (Docker) ───────────┘
          └── AudioSocket ──► Gateway Agents (echo / OpenAI Realtime assistant)
```

---

## Updated Implementation Roadmap

### Completed (Built-in SIP Dialer Milestone)
- [x] Built-in pure-Kotlin SIP + RTP dialer engine (`SipDialerEngine.kt`) using standard Android `AudioRecord`/`AudioTrack` + AEC/NS (no helper apps).
- [x] HTTPPhone-native SIP/SDP wire branding (`HTTPPhone-SIP/1.0`, `s=HTTPPhone`).
- [x] Auto-provisioning from `/v1/handset/pull` + manual SIP PBX override + Auto-answer toggle.
- [x] React Native **Dialer** tab (`SipDialerUI.js`) with registration status, incoming call answer/decline, active call timer, mute, speaker, DTMF keypad, direct SIP call, and one-tap API Echo Test.
- [x] Safe local HTTPPhone Voice Engine dev extensions (`*43` and `echo`) while keeping unauthorized PSTN outbound blocked (`Hangup(21)`).
- [x] Automated JVM unit tests + end-to-end localhost UDP SIP + RTP two-way audio loopback test (`SipDialerConfigTest.kt`, `SipAudioLoopbackTest.kt`).

### P1 — Next 1–2 Weeks
- [ ] **Push-wake (FCM high-priority data message) + HTTPS pull** to cut idle battery drain and SMS/call dispatch latency (keep long-poll `wait_ms` as fallback).
- [ ] **Live OpenAI Realtime verification** for the `assistant` agent against OpenAI's live model list over a real SIP Dialer call.
- [ ] **Split `frontend/src/main.tsx`** page by page behind a Playwright smoke test, and consolidate overlapping legacy voice docs.
- [ ] **Docker healthcheck** in `Dockerfile` and one-command `docker compose` dev stack (Gateway + HTTPPhone Voice Engine).

### P2 — Weeks 2–4
- [ ] **Cloud PSTN provider adapters** (cloud PSTN providers / SIP trunk) behind a unified `voice.outbound` route profile for teams graduating from dev SIP testing to production PSTN.
- [ ] **Kotlin SQLite SMS journal** + dual-SIM unit tests.
- [ ] **CI security & quality gates** (`pytest`, Gradle unit tests, `bandit`, `pip-audit`, secret scanning).
- [ ] Keep **Phase 5 (Postgres + multi-tenant worker ownership)** strictly separate from the self-hosted SQLite developer edition.
