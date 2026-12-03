import hmac
import json
import time
import unittest
from uuid import UUID

import httpx
import test_gateway as gateway

A, B, PHONE = gateway.A, gateway.B, gateway.PHONE

SERVICE_SECRET = "bridge-only-test-secret-value-012345"
HOOK_SECRET = "webhook-only-test-secret-value-012345"
PATH = "/api/internal/httpphone/calls"


class BluetoothTests(unittest.TestCase):
    def setUp(self):
        self.fixture = gateway.GatewayTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def client(self, mock, **options):
        return self.fixture.client(mock, bluetooth_ai_port=8000, bluetooth_ai_secret=SERVICE_SECRET, **options)

    @staticmethod
    def wait_for(fn, seconds=12):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            result = fn()
            if result:
                return result
            time.sleep(.05)
        raise AssertionError("Bluetooth fixture timed out")

    def test_call_with_dispatch_key_recovers_ambiguous_submit_and_signs_status(self):
        submits = []
        callbacks = []

        def mock(request):
            if request.url.host == "127.0.0.1":
                assert request.headers["X-HTTPPhone-Bridge-Token"] == SERVICE_SECRET
                if request.method == "POST":
                    assert request.url.path == PATH
                    payload = json.loads(request.content)
                    assert payload["recipient"] == PHONE and payload["expires"] > time.time()
                    submits.append(payload)
                    raise httpx.ReadTimeout("fixture lost the bridge response", request=request)
                sid = UUID(hex=request.url.path.split("/")[-1])
                return httpx.Response(200, json={
                    "session_id": str(sid), "status": "completed", "audio_connected": True,
                })
            assert request.url.host == "events.test"
            callbacks.append(request)
            return httpx.Response(200)

        with self.client(mock, webhook_url="https://events.test/ingest", webhook_secret=HOOK_SECRET) as client:
            self.fixture.allow(client, "voice")
            key = client.post("/v1/api-keys", headers=A, json={"name": "call", "scope": "dispatch"}).json()["token"]
            headers = {"Authorization": f"Bearer {key}"}
            body = {"provider": "bluetooth", "recipient": PHONE}
            first = self.fixture.queue(client, "/v1/calls", body, "bt-retry", auth=headers)
            self.assertEqual(first.status_code, 202, first.text)
            job_id = first.json()["id"]
            self.assertEqual(self.fixture.queue(client, "/v1/calls", body, "bt-retry", auth=headers).json()["id"], job_id)
            self.assertEqual(self.fixture.queue(client, "/v1/calls", body, "other-workspace", auth=B).status_code, 409)

            def completed():
                data = client.get(f"/v1/activity/voice/{job_id}", headers=headers).json()
                return data if data["status"] == "completed" else None

            result = self.wait_for(completed)
            self.assertEqual([event["status"] for event in result["events"]],
                             ["queued", "dispatching", "unknown", "answered", "completed"])
            self.assertEqual(len(submits), 1)
            self.assertEqual(submits[0]["job_id"], job_id)
            listing = client.get("/v1/activity/voice?provider=bluetooth", headers=headers)
            self.assertEqual(listing.status_code, 200)
            self.assertIn(job_id, listing.text)
            self.wait_for(lambda: any(json.loads(r.content)["status"] == "completed" for r in callbacks))
            for request in callbacks:
                raw = request.headers["X-Connect-Timestamp"].encode() + b"." + request.content
                self.assertEqual(request.headers["X-Connect-Signature"],
                                 "sha256=" + hmac.digest(HOOK_SECRET.encode(), raw, "sha256").hex())
                event = json.loads(request.content)
                self.assertEqual(event["job_id"], job_id)
                self.assertEqual(event["provider"], "bluetooth")
                self.assertNotIn("recipient", event)

    def test_without_consent_no_bridge_or_dial(self):
        def forbidden(_request):
            self.fail("Reached bridge without consent")

        with self.client(forbidden) as client:
            self.assertFalse(client.get("/v1/status", headers=B).json()["providers"].get("bluetooth"))
            body = {"recipient": PHONE, "provider": "bluetooth"}
            response = self.fixture.queue(client, "/v1/calls", body, "bt-no-consent")
            self.assertEqual(response.status_code, 202, response.text)
            self.fixture.wait(client, "voice", response.json()["id"], "cancelled")
            result = self.fixture.queue(client, "/v1/calls", {**body, "agent": "injected-agent"}, "bt-agent")
            self.assertEqual(result.status_code, 422)
