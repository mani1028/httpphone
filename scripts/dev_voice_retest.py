#!/usr/bin/env python3
"""Tester-style dev voice check: preflight, optional sim_sip echo call, audio plan summary.

Usage (from repo root):
  .venv/bin/python scripts/dev_voice_retest.py
  .venv/bin/python scripts/dev_voice_retest.py --place-call
  .venv/bin/python scripts/dev_voice_retest.py --place-call --recipient +1YOUR_E164

Requires gateway at HTTPPHONE_BASE (default http://192.168.0.233:8000) and admin key in data/local/admin.key.
"""

from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STACK_ENV = ROOT / "data" / "local" / "stack.env"
ADMIN_KEY = ROOT / "data" / "local" / "admin.key"


def load_stack() -> dict[str, str]:
    out: dict[str, str] = {}
    if not STACK_ENV.exists():
        return out
    for line in STACK_ENV.read_text().splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def http_json(
    method: str, url: str, key: str, body: dict | None = None, *, idempotency: str | None = None,
) -> tuple[int, object]:
    data = None if body is None else json.dumps(body).encode()
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if idempotency:
        headers["Idempotency-Key"] = idempotency
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode()
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            detail = json.loads(raw)
        except json.JSONDecodeError:
            detail = raw
        return exc.code, detail


def port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1.5):
            return True
    except OSError:
        return False


def docker_running() -> bool:
    try:
        subprocess.run(["docker", "info"], capture_output=True, check=True, timeout=10)
        return True
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="", help="Gateway base URL (default: LAN from stack.env or 192.168.0.233)")
    parser.add_argument("--place-call", action="store_true", help="Queue one sim_sip echo call if preflight passes")
    parser.add_argument("--recipient", default="", help="E.164 override (must be in SIM allowlist)")
    args = parser.parse_args()

    stack = load_stack()
    base = args.base or f"http://{stack.get('HTTPPHONE_SIM_SIP_PBX_HOST', '192.168.0.233')}:8000"
    base = base.rstrip("/")
    if not ADMIN_KEY.exists():
        print("BLOCKED: missing data/local/admin.key — start gateway with ./httpphone up once.")
        return 1
    key = ADMIN_KEY.read_text().strip()
    allow = stack.get("HTTPPHONE_SIM_SIP_TEST_NUMBERS", "(not configured)")
    recipient = args.recipient or (allow.split(",")[0] if allow.startswith("+") else "+15551234567")

    print("=== HTTPPhone dev voice retest (tester) ===\n")
    print("Audio plan when call connects:")
    print("  • Bridge phone: mute_earpiece=true → local mic/speaker cut on device (callee hears bridge PCM only).")
    print("  • echo agent: plays 523 Hz + 784 Hz chirp downlink to receiver, then repeats caller utterances.")
    print("  • Portal: Listen live or GET /v1/calls/{id}/audio for framed PCM16.\n")

    code, status = http_json("GET", f"{base}/v1/status", key)
    if code != 200:
        print(f"BLOCKED: gateway {base} status HTTP {code}: {status}")
        return 1
    caps = status.get("capabilities") or {}
    print(f"Gateway: {base}")
    print(f"  dev_sim_voice ........... {caps.get('dev_sim_voice')}")
    print(f"  sim_bridge_handset_ready {caps.get('sim_bridge_handset_ready')}")
    print(f"  call_audio .............. {caps.get('call_audio')}")
    print(f"  SIM allowlist ........... {allow}")
    print(f"  Test recipient .......... {recipient}\n")

    ari_port = int(stack.get("HTTPPHONE_SIM_SIP_ARI_PORT", "8088"))
    audio_port = int(stack.get("HTTPPHONE_SIM_SIP_AUDIO_PORT", "9094"))
    print(f"Docker daemon ............. {'up' if docker_running() else 'DOWN (start Docker Desktop)'}")
    print(f"HTTPPhone Voice Engine ARI :{ari_port} .... {'open' if port_open('127.0.0.1', ari_port) else 'closed'}")
    print(f"AudioSocket :{audio_port} ... {'open' if port_open('127.0.0.1', audio_port) else 'closed'}\n")

    blockers: list[str] = []
    if not caps.get("dev_sim_voice"):
        blockers.append("Restart stack: ./scripts/start --test-number +YOUR_E164 (needs Docker + --all).")
    if not caps.get("sim_bridge_handset_ready"):
        blockers.append("Phone: Voice bridge setup → wireless debugging pair → start helper → grant privileged access.")
    if not docker_running():
        blockers.append("Start Docker, then re-run ./httpphone up (HTTPPhone Voice Engine container).")
    if not port_open("127.0.0.1", ari_port):
        blockers.append(f"HTTPPhone Voice Engine ARI not on 127.0.0.1:{ari_port}.")

    if blockers:
        print("Preflight blockers:")
        for item in blockers:
            print(f"  • {item}")
        if not args.place_call:
            return 2
        print("\n--place-call ignored until blockers are cleared.")
        return 2

    code, sim = http_json("GET", f"{base}/v1/sim-bridge", key)
    print(f"GET /v1/sim-bridge → {code}: {json.dumps(sim, indent=2)[:500]}\n")

    if not args.place_call:
        print("Preflight OK. Re-run with --place-call to queue sim_sip echo.")
        return 0

    consent_body = {"recipient": recipient, "channel": "voice", "evidence": "dev_voice_retest.py automated tester consent"}
    ccode, _ = http_json("PUT", f"{base}/v1/consent", key, consent_body)
    if ccode != 204:
        print(f"WARN: PUT /v1/consent returned {ccode} (admin key required)")

    idem = f"two-way-echo-{int(time.time())}"
    body = {"provider": "sim_sip", "recipient": recipient, "agent": "echo", "ttl": 120}
    code, created = http_json("POST", f"{base}/v1/calls", key, body, idempotency=idem)
    print(f"POST /v1/calls → {code}: {json.dumps(created, indent=2)}")
    if code not in (200, 201):
        return 1
    job_id = created.get("id") if isinstance(created, dict) else None
    if job_id:
        print(f"\nMonitor: {base}/ → Voice job → Listen live")
        print(f"Audio WS: wss://HOST/v1/calls/{job_id}/media (Bearer dispatch/admin)")
    return 0


if __name__ == "__main__":
    sys.exit(main())