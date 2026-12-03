"""HTTPPhone client — Plivo-style SMS / call from your backend.

Replace:
  PLIVO_AUTH_ID + PLIVO_AUTH_TOKEN  →  HTTPPHONE_API_KEY
  api host / portal-api             →  HTTPPHONE_API_BASE_URL
  PLIVO_SMS_SOURCE / powerpack      →  paired phone (no env)

Env (put in your app .env):
  HTTPPHONE_API_BASE_URL=http://127.0.0.1:8000
  HTTPPHONE_API_KEY=paste-secret-from-API-keys
  HTTPPHONE_PROVIDER=handset

Requires: pip install requests
"""

from __future__ import annotations

import os
import uuid

import requests

BASE = os.environ["HTTPPHONE_API_BASE_URL"].rstrip("/")
KEY = os.environ["HTTPPHONE_API_KEY"]
PROVIDER = os.environ.get("HTTPPHONE_PROVIDER", "handset")


def _headers(idem: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {KEY}",
        "Idempotency-Key": idem,
        "Content-Type": "application/json",
    }


def send_sms(recipient: str, text: str) -> dict:
    """Same job as Plivo Message API."""
    response = requests.post(
        f"{BASE}/v1/messages",
        headers=_headers(f"sms-{uuid.uuid4()}"),
        json={"provider": PROVIDER, "recipient": recipient, "text": text},
        timeout=15,
    )
    response.raise_for_status()
    return response.json()


def place_call(recipient: str) -> dict:
    """Same job as Plivo Call API. 'From' is your paired phone SIM."""
    response = requests.post(
        f"{BASE}/v1/calls",
        headers=_headers(f"call-{uuid.uuid4()}"),
        json={"provider": PROVIDER, "recipient": recipient},
        timeout=15,
    )
    response.raise_for_status()
    return response.json()


def sms_status(job_id: str) -> dict:
    response = requests.get(
        f"{BASE}/v1/activity/sms/{job_id}",
        headers={"Authorization": f"Bearer {KEY}"},
        timeout=15,
    )
    response.raise_for_status()
    return response.json()


def voice_status(job_id: str) -> dict:
    response = requests.get(
        f"{BASE}/v1/activity/voice/{job_id}",
        headers={"Authorization": f"Bearer {KEY}"},
        timeout=15,
    )
    response.raise_for_status()
    return response.json()


if __name__ == "__main__":
    job = send_sms("+16823126281", "Your order is confirmed.")
    print(job["id"], job["status"])
    print(sms_status(job["id"]))
