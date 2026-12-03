import time
from concurrent.futures import ThreadPoolExecutor
import unittest

import test_gateway as suite


class HandsetTests(unittest.TestCase):
    def setUp(self):
        fixture = suite.GatewayTests()
        fixture.setUp()
        self.fixture = fixture
        self.addCleanup(fixture.doCleanups)

    def pair(self, client):
        code = client.post("/v1/handset/pairing-code", headers=suite.A).json()["code"]
        data = {"code": code, "name": "Test Android"}
        response = client.post("/v1/handset/pair", json=data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(client.post("/v1/handset/pair", json=data).status_code, 401)
        return {"Authorization": "Bearer " + response.json()["token"]}

    def queue(self, client, key):
        return self.fixture.queue(client, "/v1/messages", {
            **suite.SMS, "provider": "handset", "sim_slot": 2,
        }, key)

    def test_pair_and_claim_and_report(self):
        with self.fixture.client() as client:
            self.assertEqual(self.queue(client, "unpaired").status_code, 409)
            self.assertEqual(client.post("/v1/handset/pull", headers=suite.A).status_code, 401)
            auth = self.pair(client)
            self.assertEqual(client.get("/v1/status", headers=auth).status_code, 401)
            self.assertEqual(client.get("/v1/handset", headers=suite.B).json()["paired"], False)
            self.fixture.allow(client, "sms")
            job = self.queue(client, "send").json()["id"]
            pulled = client.post("/v1/handset/pull", headers=auth).json()
            self.assertEqual(pulled["job"]["id"], job)
            self.assertEqual(pulled["job"]["channel"], "sms")
            self.assertEqual(pulled["job"]["sim_slot"], 2)
            self.assertEqual(pulled["job"]["body"], suite.SMS["text"])
            self.assertGreater(pulled["dispatch_seconds"], 0)
            self.assertTrue(client.get("/v1/handset", headers=suite.A).json()["online"])
            self.assertIsNone(client.post("/v1/handset/pull", headers=auth).json()["job"])
            endpoint = f"/v1/handset/jobs/{job}/result"
            self.assertEqual(client.post(endpoint, headers=auth, json={"status": "sent"}).status_code, 204)
            self.assertEqual(client.post(endpoint, headers=auth, json={"status": "delivered"}).status_code, 204)
            self.fixture.wait(client, "sms", job, "delivered")

    def test_idle_poll_does_not_need_the_database_writer(self):
        from httpphone.handset import pull

        with self.fixture.client() as client:
            token = self.pair(client)["Authorization"].split()[-1]
            store = client.app.state.store
            pull(store, token, ["sms"])  # Authenticate and update the heartbeat first.
            with ThreadPoolExecutor(max_workers=1) as pool:
                with store.connection(True):
                    idle = pool.submit(pull, store, token, ["sms"]).result(timeout=2)
                    cloud_idle = pool.submit(store.claim, "sms").result(timeout=2)
            self.assertIsNone(idle["job"])
            self.assertIn("sms", idle["enabled_channels"])
            self.assertIsNone(cloud_idle)

    def test_concurrent_hot_pulls_only_claim_a_job_once(self):
        from httpphone.handset import pull

        with self.fixture.client() as client:
            first = self.pair(client)["Authorization"].split()[-1]
            second = self.pair(client)["Authorization"].split()[-1]
            store = client.app.state.store
            for token in (first, second):
                pull(store, token, ["sms"])
            self.fixture.allow(client, "sms")
            queued = self.queue(client, "work-race").json()["id"]
            with ThreadPoolExecutor(max_workers=2) as pool:
                claims = list(pool.map(lambda token: pull(store, token, ["sms"])["job"], (first, second)))
            self.assertEqual([job["id"] for job in claims if job], [queued])

    def test_pull_can_exclude_sms_when_the_phone_is_rate_limited(self):
        with self.fixture.client() as client:
            auth = self.pair(client)
            self.fixture.allow(client, "sms")
            self.fixture.allow(client, "voice")
            sms = self.queue(client, "held-sms").json()["id"]
            call = self.fixture.queue(client, "/v1/calls", {
                "provider": "handset", "recipient": suite.PHONE, "ttl": 60,
            }, "held-call")
            self.assertEqual(call.status_code, 202)
            voice_only = client.post("/v1/handset/pull", headers=auth, json={"channels": ["voice"]}).json()
            self.assertEqual(voice_only["job"]["id"], call.json()["id"])
            self.assertIsNone(client.post("/v1/handset/pull", headers=auth, json={"channels": ["voice"]}).json()["job"])
            heartbeat = client.post("/v1/handset/pull", headers=auth, json={"channels": []})
            self.assertEqual(heartbeat.status_code, 200)
            self.assertIsNone(heartbeat.json()["job"])
            self.assertIn("sms", heartbeat.json()["enabled_channels"])
            self.assertTrue(client.get("/v1/handset", headers=suite.A).json()["online"])
            self.assertEqual(client.get(f"/v1/activity/sms/{sms}", headers=suite.A).json()["status"], "queued")
            self.assertEqual(client.post("/v1/handset/pull", headers=auth, json={}).json()["job"]["id"], sms)
            for bad in ({"channels": ["sms; DROP"]}, {"extra": 1}):
                self.assertEqual(client.post("/v1/handset/pull", headers=auth, json=bad).status_code, 422)

    def test_failure_reason_is_recorded_without_trusting_free_text(self):
        with self.fixture.client() as client:
            auth = self.pair(client)
            self.fixture.allow(client, "sms")
            job = self.queue(client, "limited").json()["id"]
            client.post("/v1/handset/pull", headers=auth).raise_for_status()
            endpoint = f"/v1/handset/jobs/{job}/result"
            self.assertEqual(client.post(endpoint, headers=auth, json={"status": "failed", "reason": "<b>x</b>"}).status_code, 422)
            self.assertEqual(client.post(endpoint, headers=auth, json={"status": "failed", "reason": "sms_limit"}).status_code, 204)
            detail = client.get(f"/v1/activity/sms/{job}", headers=suite.A).json()
            self.assertEqual(detail["status"], "failed")
            self.assertIn("sending limit", detail["events"][-1]["detail"])

    def test_pairing_a_second_phone_keeps_the_first_and_its_queue(self):
        # Several phones per workspace: a new pairing adds a phone; it does not replace the one already paired.
        with self.fixture.client() as client:
            first = self.pair(client)
            self.fixture.allow(client, "sms")
            job = self.queue(client, "waiting").json()["id"]
            second = self.pair(client)
            self.assertEqual(client.post("/v1/handset/pull", headers=first).json()["job"]["id"], job)
            self.assertIsNone(client.post("/v1/handset/pull", headers=second).json()["job"])

    def test_late_receipt_recovers_unknown_without_reclaim(self):
        from httpphone.handset import sweep

        with self.fixture.client() as client:
            auth = self.pair(client)
            self.fixture.allow(client, "sms")
            job = self.queue(client, "claim").json()["id"]
            client.post("/v1/handset/pull", headers=auth).raise_for_status()
            store = client.app.state.store
            with store.connection(True) as db:
                db.execute("UPDATE jobs SET updated=? WHERE id=?", (time.time() - 500, job))
            sweep(store)
            self.fixture.wait(client, "sms", job, "unknown")
            self.assertIsNone(client.post("/v1/handset/pull", headers=auth).json()["job"])
            client.post(f"/v1/handset/jobs/{job}/result", headers=auth, json={"status": "sent"}).raise_for_status()
            self.fixture.wait(client, "sms", job, "sent")

    def test_handset_rejects_spoken_text_and_requires_consent(self):
        with self.fixture.client() as client:
            auth = self.pair(client)
            blocked = self.fixture.queue(client, "/v1/calls", {
                "provider": "handset", "recipient": suite.PHONE, "text": "script", "ttl": 60,
            }, "spoken")
            self.assertEqual(blocked.status_code, 422)
            job = self.queue(client, "no-consent").json()["id"]
            self.assertIsNone(client.post("/v1/handset/pull", headers=auth).json()["job"])
            self.fixture.wait(client, "sms", job, "cancelled")

    def test_handset_voice_dial_statuses(self):
        with self.fixture.client() as client:
            auth = self.pair(client)
            self.fixture.allow(client, "voice")
            job = self.fixture.queue(client, "/v1/calls", {
                "provider": "handset", "recipient": suite.PHONE, "ttl": 60,
            }, "dial").json()["id"]
            pulled = client.post("/v1/handset/pull", headers=auth).json()
            self.assertEqual(pulled["job"]["id"], job)
            self.assertEqual(pulled["job"]["channel"], "voice")
            endpoint = f"/v1/handset/jobs/{job}/result"
            self.assertEqual(client.post(endpoint, headers=auth, json={"status": "delivered"}).status_code, 422)
            self.assertEqual(client.post(endpoint, headers=auth, json={"status": "ringing"}).status_code, 204)
            self.assertEqual(client.post(endpoint, headers=auth, json={"status": "answered"}).status_code, 204)
            self.assertEqual(client.post(endpoint, headers=auth, json={"status": "completed"}).status_code, 204)
            self.fixture.wait(client, "voice", job, "completed")

    def test_handset_inbound_dedupes_and_webhooks(self):
        import hmac
        import json
        import time

        import httpx

        calls = []

        def mock(request):
            calls.append(request)
            return httpx.Response(200)

        secret = "inbound-webhook-secret-value-0123456789"
        with self.fixture.client(mock) as client:
            auth = self.pair(client)
            client.put("/v1/webhooks", headers=suite.A, json={
                "url": "https://app.test/hooks/inbound", "secret": secret, "enabled": True,
            }).raise_for_status()
            payload = {
                "id": "in-test-message-001",
                "sender": "+12025550199",
                "message": "Hello from customer",
                "received_at": "1710000000000",
            }
            self.assertEqual(client.post("/v1/handset/inbound", headers=auth, json=payload).status_code, 204)
            self.assertEqual(client.post("/v1/handset/inbound", headers=auth, json=payload).status_code, 204)
            inbox = client.get("/v1/inbox/events", headers=suite.A).json()
            self.assertEqual(len(inbox), 1)
            self.assertEqual(inbox[0]["sender"], payload["sender"])
            self.assertEqual(inbox[0]["message"], payload["message"])
            deadline = time.monotonic() + 3
            while not calls and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertEqual(len(calls), 1)
            body = json.loads(calls[0].content)
            self.assertEqual(body["type"], "message.received")
            self.assertEqual(body["sender"], payload["sender"])
            data = calls[0].headers["X-Connect-Timestamp"].encode() + b"." + calls[0].content
            self.assertEqual(
                calls[0].headers["X-Connect-Signature"],
                "sha256=" + hmac.digest(secret.encode(), data, "sha256").hex(),
            )
