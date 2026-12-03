"""HTTPPhone client for paired Android phones and the simulator."""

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
    """Queue an SMS using the configured route."""
    response = requests.post(
        f"{BASE}/v1/messages",
        headers=_headers(f"sms-{uuid.uuid4()}"),
        json={"provider": PROVIDER, "recipient": recipient, "text": text},
        timeout=15,
    )
    response.raise_for_status()
    return response.json()


def place_call(recipient: str) -> dict:
    """Queue a voice call using the configured route."""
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
