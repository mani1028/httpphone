import asyncio
import hmac
import json
import socket
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from httpphone.config import Settings
from httpphone.main import create_app
from httpphone.store import Problem, Store

ADMIN = "studio-admin-key-for-testing-only-0123456789"
OTHER = "second-admin-key-for-testing-only-0123456789"
PHONE = "+12025550123"
A = {"Authorization": f"Bearer {ADMIN}"}
B = {"Authorization": f"Bearer {OTHER}"}
SMS = {"recipient": PHONE, "text": "నమస్కారం"}


def free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def distinct_tcp_ports(count: int = 2) -> tuple[int, ...]:
    ports: set[int] = set()
    while len(ports) < count:
        ports.add(free_tcp_port())
    return tuple(ports)


def settings(db, **overrides):
    base = Settings(
        db=db, bootstrap={"studio": ADMIN, "other": OTHER}, live_workspace="studio",
        cloud_workspaces=frozenset(["studio"]),
        sms_url="", sms_user="", sms_pass="", public_url="",
        webhook_url="", webhook_secret="", max_per_minute=50,
    )
    return replace(base, **overrides)


class GatewayTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = str(Path(folder.name) / "gateway.sqlite3")
        self.config = settings(self.db)

    def client(self, mock=None, **overrides):
        options = replace(self.config, **overrides)
        transport = httpx.MockTransport(mock) if mock else None
        return TestClient(create_app(options, transport))

    def queue(self, client, path, payload, key, auth=A):
        return client.post(path, json=payload, headers={**auth, "Idempotency-Key": key})

    def wait(self, client, channel, job, expected):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            response = client.get(f"/v1/activity/{channel}/{job}", headers=A)
            if response.status_code == 200 and response.json()["status"] == expected:
                return response.json()
            time.sleep(.02)
        self.fail(f"Expected {expected}: {response.text}")

    def allow(self, client, channel):
        result = client.put("/v1/consent", json={"recipient": PHONE, "channel": channel, "evidence": "test"}, headers=A)
        self.assertEqual(result.status_code, 204)

    def pair(self, client, auth=A, name="Phone"):
        code = client.post("/v1/handset/pairing-code", headers=auth, json={"phone_label": name}).json()["code"]
        token = client.post("/v1/handset/pair", json={"code": code, "name": name}).json()["token"]
        return {"Authorization": f"Bearer {token}"}

    def test_unified_routes_reuse_jobs_and_workspace_authorization(self):
        with self.client() as c:
            self.pair(c)
            first = self.queue(c, "/api/v1/sms/send", SMS, "same").json()
            self.assertEqual(self.queue(c, "/v1/messages", SMS, "same").json()["id"], first["id"])
            self.assertEqual(self.queue(c, "/api/v1/sms/send", dict(SMS, channel="whatsapp"), "bad").status_code, 422)
            self.assertEqual(self.queue(c, "/api/v1/voice/call", {"recipient": PHONE}, "voice").status_code, 202)
            self.assertEqual(c.get("/api/v1/activity", headers=A).json()["total"], 2)
            self.assertEqual(c.get("/api/v1/activity", headers=B).json()["items"], [])
            self.assertEqual(c.get("/api/v1/connections", headers=A).json()["whatsapp"], [])
            self.assertEqual(c.get("/api/v1/status", headers=A).json(), c.get("/v1/status", headers=A).json())

    def test_meta_send_receipts_and_stop(self):
        calls = []
        def mock(req):
            calls.append(json.loads(req.content))
            return httpx.Response(200, json={"messages": [{"id": "wamid.123"}]})
        def event(c, value, signature=True):
            value["metadata"] = {"phone_number_id": "123"}
            raw = json.dumps({"object": "whatsapp_business_account", "entry": [{"changes": [
                {"field": "messages", "value": value}]}]}).encode()
            mac = hmac.digest(b"secret", raw, "sha256").hex() if signature else ""
            return c.post("/callbacks/whatsapp/meta", content=raw, headers={"X-Hub-Signature-256": "sha256=" + mac})
        with self.client(mock, meta_phone="123", meta_version="v23.0", meta_token="access",
                         meta_app_secret="secret", meta_verify="verify") as c:
            self.assertEqual(c.get("/api/v1/connections", headers=B).json()["whatsapp"], [])
            self.assertEqual(event(c, {}, False).status_code, 403)
            self.allow(c, "whatsapp")
            # A read receipt can arrive before the send response is committed.
            self.assertEqual(event(c, {"statuses": [{"id": "wamid.123", "status": "read"}]}).status_code, 200)
            data = dict(SMS, provider="meta", media={"id": "345"})
            job = self.queue(c, "/api/v1/whatsapp/send", data, "wa").json()
            self.wait(c, "whatsapp", job["id"], "read")
            self.assertEqual(calls[0]["image"], {"id": "345", "caption": SMS["text"]})
            incoming = {"messages": [{"id": "in1", "from": PHONE[1:], "type": "text", "text": {"body": "STOP"}}]}
            for _ in range(2):
                self.assertEqual(event(c, incoming).status_code, 200)
            rows = c.get("/api/v1/activity", headers=A).json()["items"]
            self.assertEqual([r["text"] for r in rows if r["status"] == "received"], ["STOP"])
            stopped = self.queue(c, "/api/v1/whatsapp/send", data, "stopped").json()
            self.wait(c, "whatsapp", stopped["id"], "cancelled")
            self.assertEqual(len(calls), 1)

    def test_meta_template_and_unified_sms_inbox(self):
        calls = []
        def mock(req):
            calls.append(json.loads(req.content))
            return httpx.Response(200, json={"messages": [{"id": "accepted"}]})
        with self.client(mock, meta_phone="123", meta_version="v23.0", meta_token="access") as c:
            self.allow(c, "whatsapp")
            payload = {"recipient": PHONE, "provider": "meta",
                       "template": {"name": "service_update", "language": "en_US", "parameters": ["order"]}}
            job = self.queue(c, "/api/v1/whatsapp/send", payload, "template").json()
            self.wait(c, "whatsapp", job["id"], "provider_accepted")
            self.assertEqual(calls[0]["template"]["components"][0]["parameters"][0]["text"], "order")
            store = c.app.state.store
            with store.connection(True) as db:
                db.execute("INSERT INTO inbound VALUES (?,?,?,?,?,?,?)",
                           ("studio", "local-server", "event-id", PHONE, "inbound text", "", time.time()))
            activity = c.get("/api/v1/activity?limit=1", headers=A).json()
            self.assertEqual(activity["total"], 2)
            self.assertEqual(activity["items"][0]["text"], "inbound text")
            self.assertEqual(c.get("/api/v1/activity", headers=B).json()["total"], 0)

    def test_openwa_qr_send_status_and_workspace_binding(self):
        sid = "c926e692-805c-41f3-818f-6e5add5df8bb"
        def mock(req):
            path = req.url.path
            self.assertEqual(req.headers["X-API-Key"], "private")
            if path == "/api/sessions":
                return httpx.Response(200, json=[{"name": req.url.params["name"], "id": sid, "status": "ready"}])
            if path.endswith("/qr"):
                return httpx.Response(200, json={"qrCode": "data:image/png;base64,xyz"})
            self.assertEqual(path, f"/api/sessions/{sid}/messages/send-text")
            self.assertEqual(json.loads(req.content)["chatId"], PHONE[1:] + "@c.us")
            return httpx.Response(200, json={"messageId": "wa-1"})
        with self.client(mock, openwa_url="http://private", openwa_key="private") as c:
            self.assertIn("qr", c.post("/api/v1/connections/openwa/qr", headers=A).json())
            self.assertEqual(c.post("/api/v1/connections/openwa/qr", headers=B).status_code, 404)
            self.allow(c, "whatsapp")
            job = self.queue(c, "/api/v1/whatsapp/send", dict(SMS, provider="openwa"), "send").json()
            self.wait(c, "whatsapp", job["id"], "provider_accepted")

    def test_voice_readiness_on_sim_bridge_includes_checks(self):
        with self.client() as client:
            body = client.get("/v1/sim-bridge", headers=A).json()
            self.assertIn("voice_readiness", body)
            self.assertIn("checks", body["voice_readiness"])
            self.assertIn("available", body)

    def test_unified_activity_filters_and_device_isolation(self):
        with self.client() as c:
            code_a = c.post("/v1/handset/pairing-code", headers=A, json={"phone_label": "Alpha"}).json()["code"]
            p_a = c.post("/v1/handset/pair", json={"code": code_a, "name": "Alpha"}).json()
            code_b = c.post("/v1/handset/pairing-code", headers=A, json={"phone_label": "Beta"}).json()["code"]
            p_b = c.post("/v1/handset/pair", json={"code": code_b, "name": "Beta"}).json()
            phones = {row["name"]: row["id"] for row in c.get("/v1/handset", headers=A).json()["phones"]}
            alpha_id, beta_id = phones["Alpha"], phones["Beta"]

            web_call = self.queue(c, "/v1/calls", {"recipient": PHONE, "provider": "web"}, "call-1").json()["id"]
            alpha_sms = self.queue(c, "/v1/messages", dict(SMS, provider="handset", device=alpha_id), "alpha-1").json()["id"]
            beta_sms = self.queue(c, "/v1/messages", dict(SMS, provider="handset", device=beta_id), "beta-1").json()["id"]
            c.post("/v1/handset/inbound", headers={"Authorization": "Bearer " + p_a["token"]},
                   json={"id": "inbound-alpha-1", "sender": "+12025550199", "message": "hello alpha"})

            self.assertEqual(c.get("/api/v1/activity?channel=voice", headers=A).json()["total"], 1)
            self.assertEqual(c.get("/api/v1/activity?provider=web", headers=A).json()["total"], 1)
            self.assertEqual(c.get("/api/v1/activity?provider=web", headers=A).json()["items"][0]["id"], web_call)
            self.assertEqual(c.get("/api/v1/activity?status=received", headers=A).json()["total"], 1)
            alpha_rows = c.get(f"/api/v1/activity?device={alpha_id}", headers=A).json()
            self.assertEqual(alpha_rows["total"], 2)
            self.assertEqual({r["id"] for r in alpha_rows["items"] if r["status"] != "received"}, {alpha_sms})
            self.assertEqual(c.get(f"/api/v1/activity?device={beta_id}&status=received", headers=A).json()["total"], 0)
            self.assertEqual(c.get("/api/v1/activity?recipient=0199", headers=A).json()["total"], 1)
            self.assertEqual(c.get("/api/v1/activity?status=bogus", headers=A).status_code, 422)
            self.assertEqual(c.get("/api/v1/activity?since=20&until=10", headers=A).status_code, 422)

            bound_key = c.post("/v1/api-keys", headers=A,
                               json={"name": "alpha-read", "scope": "read", "device": alpha_id}).json()["token"]
            self.assertEqual(c.get(f"/api/v1/activity?device={beta_id}",
                                   headers={"Authorization": f"Bearer {bound_key}"}).status_code, 403)
            self.assertEqual(c.get("/api/v1/activity",
                                   headers={"Authorization": f"Bearer {bound_key}"}).json()["total"], 2)
            self.assertNotIn(beta_sms, [r["id"] for r in c.get("/api/v1/activity",
                                                                headers={"Authorization": f"Bearer {bound_key}"}).json()["items"]])

    def test_outbound_client_is_lazy_and_closed_on_shutdown(self):
        calls = []
        def mock(request):
            calls.append(request.url.path)
            return httpx.Response(200, json={"status": "pass"})

        with self.client(mock, sms_url="http://android.test", sms_user="test", sms_pass="test") as client:
            providers = client.app.state.providers
            self.assertIsNone(providers._client)
            self.pair(client)
            response = self.queue(client, "/v1/messages", SMS, "lazy-handset")
            self.assertEqual(response.status_code, 202)
            self.assertIsNone(providers._client)
            self.assertEqual(client.get("/v1/integrations/android/health", headers=A).status_code, 200)
            outbound = providers._client
            self.assertIsNotNone(outbound)
            self.assertFalse(outbound.is_closed)
            self.assertEqual(calls, ["/health"])
        self.assertTrue(outbound.is_closed)

    def test_handset_queue_and_idempotency(self):
        with self.client() as client:
            self.assertEqual(client.get("/health").json(), {"status": "ok"})
            self.assertEqual(client.get("/v1/status").status_code, 401)
            phone = self.pair(client)
            self.allow(client, "sms")
            self.allow(client, "voice")
            response = self.queue(client, "/v1/messages", SMS, "request-1")
            self.assertEqual(response.status_code, 202)
            job = response.json()["id"]
            pulled = client.post("/v1/handset/pull", headers=phone).json()["job"]
            self.assertEqual(pulled["id"], job)
            client.post(f"/v1/handset/jobs/{job}/result", headers=phone, json={"status": "sent"}).raise_for_status()
            client.post(f"/v1/handset/jobs/{job}/result", headers=phone, json={"status": "delivered"}).raise_for_status()
            result = self.wait(client, "sms", job, "delivered")
            self.assertEqual([event["status"] for event in result["events"]],
                             ["queued", "dispatching", "sent", "delivered"])
            self.assertEqual(self.queue(client, "/v1/messages", SMS, "request-1").json()["id"], job)
            self.assertEqual(self.queue(client, "/v1/messages", {**SMS, "text": "changed"}, "request-1").status_code, 409)
            self.assertEqual(client.get(f"/v1/activity/sms/{job}", headers=B).status_code, 404)
            call = self.queue(client, "/v1/calls", {"recipient": PHONE}, "request-2")
            self.assertEqual(call.status_code, 202)

    def test_key_scope_revocation_and_pause(self):
        with self.client() as client:
            all_key = client.post("/v1/api-keys", json={"name": "full", "scope": "admin"}, headers=A)
            self.assertEqual(all_key.status_code, 201)
            self.assertEqual(all_key.json()["scope"], "admin")
            admin_headers = {"Authorization": "Bearer " + all_key.json()["token"]}
            self.assertEqual(client.get("/v1/api-keys", headers=admin_headers).status_code, 200)
            updated = client.put(
                "/v1/api-keys/" + all_key.json()["id"],
                json={"name": "full-renamed", "scope": "dispatch"},
                headers=A,
            )
            self.assertEqual(updated.status_code, 200)
            self.assertEqual(updated.json()["name"], "full-renamed")
            self.assertEqual(updated.json()["scope"], "dispatch")
            rotated = client.post("/v1/api-keys/" + all_key.json()["id"] + "/rotate", headers=A)
            self.assertEqual(rotated.status_code, 200)
            self.assertTrue(rotated.json()["token"].startswith("hp_"))
            self.assertEqual(client.get("/v1/status", headers=admin_headers).status_code, 401)
            admin_headers = {"Authorization": "Bearer " + rotated.json()["token"]}
            self.assertEqual(client.get("/v1/status", headers=admin_headers).json()["scope"], "dispatch")
            key = client.post("/v1/api-keys", json={"name": "monitor", "scope": "read"}, headers=A).json()
            scoped = {"Authorization": "Bearer " + key["token"]}
            self.assertEqual(client.get("/v1/activity/sms", headers=scoped).status_code, 200)
            self.assertEqual(client.get("/v1/inbox/events", headers=scoped).status_code, 403)
            self.assertEqual(self.queue(client, "/v1/messages", SMS, "request-1", scoped).status_code, 403)
            listed = client.get("/v1/api-keys", headers=A).json()
            self.assertNotIn("token", listed[0])
            self.assertEqual(client.delete("/v1/api-keys/" + key["id"], headers=B).status_code, 404)
            self.assertEqual(client.delete("/v1/api-keys/" + key["id"], headers=A).status_code, 204)
            self.assertEqual(client.get("/v1/status", headers=scoped).status_code, 401)
            client.put("/v1/settings", json={"sms": False, "voice": True}, headers=A)
            self.assertEqual(self.queue(client, "/v1/messages", SMS, "request-2").status_code, 409)
            self.assertTrue(client.get("/v1/status", headers=B).json()["services"]["sms"])

    def test_android_timeout_reconciles_without_repeat(self):
        sent = []

        def mock(request):
            if request.method == "POST":
                payload = json.loads(request.content)
                sent.append(payload)
                raise httpx.ReadTimeout("Disconnected after submission", request=request)
            if request.url.path == "/inbox":
                return httpx.Response(200, json=[{"sender": PHONE}])
            return httpx.Response(200, json={"id": sent[0]["id"], "state": "Delivered"})

        config = {"sms_url": "http://android.test", "sms_user": "app", "sms_pass": "secret"}
        with self.client(mock, **config) as client:
            self.allow(client, "sms")
            request = {**SMS, "provider": "android", "sim_slot": 2}
            self.assertEqual(self.queue(client, "/v1/messages", request, "send", B).status_code, 409)
            job = self.queue(client, "/v1/messages", request, "send").json()["id"]
            self.wait(client, "sms", job, "unknown")
            self.assertEqual(client.get("/v1/inbox", headers=A).status_code, 200)
        with self.client(mock, **config) as client:
            self.wait(client, "sms", job, "delivered")
            self.assertEqual(self.queue(client, "/v1/messages", request, "send").json()["id"], job)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["textMessage"]["text"], SMS["text"])
        self.assertEqual(sent[0]["simNumber"], 2)

    def test_android_offline_job_retries_after_restart(self):
        accepted = []
        attempts = []

        def mock(request):
            payload = json.loads(request.content)
            attempts.append(payload["id"])
            if len(attempts) == 1:
                raise httpx.ConnectError("Phone unreachable", request=request)
            accepted.append(payload["id"])
            return httpx.Response(200, json={"id": payload["id"], "state": "Delivered"})

        config = {"sms_url": "http://android.test", "sms_user": "app", "sms_pass": "secret"}
        with self.client(mock, **config) as client:
            self.allow(client, "sms")
            response = self.queue(client, "/v1/messages", {**SMS, "provider": "android", "sim_slot": 2}, "offline")
            job = response.json()["id"]
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                info = client.get(f"/v1/activity/sms/{job}", headers=A).json()
                if info["status"] == "queued" and info["connection_retries"] == 1:
                    break
                time.sleep(.02)
            self.assertEqual(info["connection_retries"], 1)
            self.assertEqual(info["status"], "queued")
            self.assertEqual(attempts, [job])
        store = Store(self.config)
        with store.connection(True) as db:
            db.execute("UPDATE jobs SET not_before=0 WHERE id=?", (job,))
        with self.client(mock, **config) as client:
            self.wait(client, "sms", job, "delivered")
        self.assertEqual(attempts, [job, job])
        self.assertEqual(accepted, [job])

    def test_android_offline_job_expires_without_resending(self):
        store = Store(self.config)
        store.initialize()
        store.consent("studio", PHONE, "sms", "test")
        payload = {**SMS, "provider": "android", "ttl": 60}
        job_id = store.submit("studio", "sms", payload, "deadline")["id"]
        job = store.claim("sms")
        store.defer_android_connection(job)
        with store.connection(True) as db:
            db.execute("UPDATE jobs SET expires=0,not_before=0 WHERE id=?", (job_id,))
        self.assertIsNone(store.claim("sms"))
        self.assertEqual(store.get(job_id)["status"], "expired")

    def test_android_incoming_signature_and_replay(self):
        secret = "android-signing-key-for-testing-only"
        with self.client(sms_url="http://android.test", sms_user="app", sms_pass="secret",
                         android_webhook_secret=secret) as client:
            payload = {"event": "sms:received", "deviceId": "device-a", "id": "callback-id",
                       "payload": {"messageId": "sample", "sender": PHONE, "message": "Hello"}}
            body = json.dumps(payload).encode()
            timestamp = str(int(time.time()))
            signature = hmac.digest(secret.encode(), body + timestamp.encode(), "sha256").hex()
            headers = {"X-Timestamp": timestamp, "X-Signature": signature}
            self.assertEqual(client.post("/v1/android/events", content=body, headers={**headers, "X-Signature": "bad"}).status_code, 403)
            self.assertEqual(client.post("/v1/android/events", content=body, headers=headers).status_code, 204)
            self.assertEqual(client.post("/v1/android/events", content=body, headers=headers).status_code, 204)
            self.assertEqual(len(client.get("/v1/inbox/events", headers=A).json()), 1)
            self.assertEqual(client.get("/v1/inbox/events", headers=B).json(), [])

    def test_worker_restart_marks_dispatching_unknown(self):
        store = Store(self.config)
        store.initialize()
        store.consent("studio", PHONE, "sms", "test")
        payload = {**SMS, "provider": "android", "ttl": 60}
        interrupted = store.submit("studio", "sms", payload, "second")["id"]
        self.assertEqual(store.claim("sms")["id"], interrupted)
        store.initialize()
        self.assertEqual(store.get(interrupted)["status"], "unknown")
        self.assertIsNone(store.claim("sms"))

    def test_concurrent_idempotency(self):
        store = Store(self.config)
        store.initialize()
        payload = {**SMS, "provider": "handset", "ttl": 60}
        with ThreadPoolExecutor(max_workers=12) as pool:
            jobs = list(pool.map(lambda _: store.submit("studio", "sms", payload, "duplicate"), range(20)))
        self.assertEqual(len({job["id"] for job in jobs}), 1)
        self.assertEqual(len(store.history("studio", "sms", 100, 0)), 1)

    def test_idle_webhook_probe_is_read_only_and_respects_due_times(self):
        store = Store(self.config)
        store.initialize()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with store.connection(True):
                self.assertFalse(pool.submit(store.webhooks_due).result(timeout=2))
        now = time.time()
        with store.connection(True) as db:
            db.execute("INSERT INTO webhook_outbox(workspace,body,due) VALUES ('studio','{}',?)", (now + 60,))
        self.assertFalse(store.webhooks_due())
        with store.connection(True) as db:
            db.execute("UPDATE webhook_outbox SET due=?", (now - 1,))
        self.assertTrue(store.webhooks_due())
        with store.connection(True) as db:
            db.execute("UPDATE webhook_outbox SET status='sent'")
        self.assertFalse(store.webhooks_due())

    def test_webhook_due_probe_checks_job_delivery_queue_too(self):
        store = Store(replace(self.config, webhook_url="https://events.test/hooks",
                              webhook_secret="test-only-webhook-secret-0123456789"))
        store.initialize()
        job = store.submit("studio", "sms", {**SMS, "provider": "handset", "ttl": 60}, "webhook-check")
        self.assertTrue(store.webhooks_due())
        self.assertEqual(store.next_delivery()["job_id"], job["id"])
        with store.connection(True) as db:
            db.execute("UPDATE deliveries SET due=?", (time.time() + 60,))
        self.assertFalse(store.webhooks_due())

    def test_webhook_outbox_signs_and_retries(self):
        calls = []

        def mock(request):
            if request.url.host == "android.test":
                return httpx.Response(200, json={"id": "provider-ref", "state": "Delivered"})
            calls.append(request)
            return httpx.Response(503 if len(calls) == 1 else 200)

        secret = "webhook-key-for-testing-only-0123456789"
        with self.client(mock, sms_url="http://android.test", sms_user="app", sms_pass="secret",
                         webhook_url="https://events.test/ingest", webhook_secret=secret) as client:
            self.allow(client, "sms")
            response = self.queue(client, "/v1/messages", {**SMS, "provider": "android"}, "hook")
            self.wait(client, "sms", response.json()["id"], "delivered")
            deadline = time.monotonic() + 3
            while len(calls) < 3 and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertEqual(len(calls), 3)
            for request in calls:
                data = request.headers["X-Connect-Timestamp"].encode() + b"." + request.content
                self.assertEqual(request.headers["X-Connect-Signature"], "sha256=" + hmac.digest(secret.encode(), data, "sha256").hex())
                body = json.loads(request.content)
                self.assertNotIn("recipient", body)
                self.assertNotIn("webhook_secret", body)
                self.assertEqual(body["workspace"], "studio")
                self.assertEqual(body["delivery_id"], f'{body["job_id"]}:{body["event_id"]}')
            store = Store(self.config)
            with store.connection(True) as db:
                db.execute("UPDATE deliveries SET due=0 WHERE status='pending'")
            # The fixture forces a retry deadline directly in SQLite; wake the worker after the edit.
            client.portal.call(client.app.state.providers.webhook_wake.set)
            deadline = time.monotonic() + 3
            while len(calls) < 4 and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertEqual(calls[0].content, calls[3].content)

    def test_workspace_webhook_overrides_environment(self):
        calls = []

        def mock(request):
            calls.append(request)
            return httpx.Response(200)

        secret = "portal-webhook-secret-value-0123456789ab"
        with self.client(mock, webhook_url="https://env.test/hooks",
                         webhook_secret="environment-webhook-secret-0123456789") as client:
            self.assertTrue(client.get("/v1/status", headers=A).json()["webhook_enabled"])
            saved = client.put("/v1/webhooks", headers=A, json={
                "url": "https://app.test/hooks/connect", "secret": secret, "enabled": True,
            })
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(saved.json()["source"], "workspace")
            self.allow(client, "sms")
            # Pair is not required for simulator; use android-less path via handset after pair.
            code = client.post("/v1/handset/pairing-code", headers=A).json()["code"]
            token = client.post("/v1/handset/pair", json={"code": code, "name": "Hook Phone"}).json()["token"]
            phone = {"Authorization": "Bearer " + token}
            job = self.queue(client, "/v1/messages", {**SMS, "provider": "handset"}, "portal-hook").json()["id"]
            pulled = client.post("/v1/handset/pull", headers=phone).json()["job"]
            self.assertEqual(pulled["id"], job)
            client.post(f"/v1/handset/jobs/{job}/result", headers=phone, json={"status": "sent"}).raise_for_status()
            client.post(f"/v1/handset/jobs/{job}/result", headers=phone, json={"status": "delivered"}).raise_for_status()
            self.wait(client, "sms", job, "delivered")
            deadline = time.monotonic() + 3
            while not calls and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(calls)
            self.assertEqual(calls[0].url.host, "app.test")
            data = calls[0].headers["X-Connect-Timestamp"].encode() + b"." + calls[0].content
            self.assertEqual(
                calls[0].headers["X-Connect-Signature"],
                "sha256=" + hmac.digest(secret.encode(), data, "sha256").hex(),
            )
            self.assertEqual(client.delete("/v1/webhooks", headers=A).status_code, 204)

    def test_recipient_authorizations_are_editable_and_scoped(self):
        with self.client() as client:
            self.allow(client, "sms")
            self.allow(client, "voice")
            payload = {"recipient": PHONE, "channel": "sms", "evidence": "updated evidence"}
            self.assertEqual(client.put("/v1/consent", headers=A, json=payload).status_code, 204)
            self.assertEqual(client.get("/v1/consent?limit=1", headers=A).json()[0]["evidence"], "updated evidence")
            self.assertEqual(client.get("/v1/consent?limit=1&offset=1", headers=A).json()[0]["channel"], "voice")
            self.assertEqual(client.get("/v1/consent", headers=B).json(), [])
            key = client.post("/v1/api-keys", headers=A, json={"name": "dispatch", "scope": "dispatch"}).json()["token"]
            self.assertEqual(client.get("/v1/consent", headers={"Authorization": f"Bearer {key}"}).status_code, 403)
            client.put("/v1/consent", headers=A, json={**payload, "evidence": ""})
            self.assertEqual([item["channel"] for item in client.get("/v1/consent", headers=A).json()], ["voice"])

    def test_history_filters_metrics_and_pause_visibility(self):
        with self.client() as client:
            phone = self.pair(client)
            self.allow(client, "sms")
            first = self.queue(client, "/v1/messages", SMS, "first").json()["id"]
            client.put("/v1/consent", json={"recipient": "+12025550124", "channel": "sms", "evidence": "test"}, headers=A)
            second = self.queue(client, "/v1/messages", {**SMS, "recipient": "+12025550124"}, "second").json()["id"]
            for _ in range(2):
                pulled = client.post("/v1/handset/pull", headers=phone).json()["job"]
                client.post(f"/v1/handset/jobs/{pulled['id']}/result", headers=phone, json={"status": "sent"}).raise_for_status()
                client.post(f"/v1/handset/jobs/{pulled['id']}/result", headers=phone, json={"status": "delivered"}).raise_for_status()
            self.wait(client, "sms", first, "delivered")
            self.wait(client, "sms", second, "delivered")
            client.put("/v1/settings", headers=A, json={"sms": False, "voice": True})
            result = client.get("/v1/activity/sms", headers=A, params={
                "recipient": "0123", "status": "delivered", "provider": "handset",
            })
            self.assertEqual([record["id"] for record in result.json()], [first])
            self.assertEqual(client.get("/v1/activity/sms?status=invalid", headers=A).status_code, 422)
            self.assertEqual(client.get("/v1/activity/sms?limit=1&offset=1", headers=A).json()[0]["id"], first)
            self.assertEqual(client.get("/v1/metrics", headers=A).json()["activity"][0]["count"], 2)
            self.assertEqual(client.get("/v1/metrics", headers=B).json()["activity"], [])

    def test_history_total_and_date_range_are_tenant_scoped_and_bounded(self):
        with self.client() as client:
            self.pair(client)
            first = self.queue(client, "/v1/messages", SMS, "range-first").json()["id"]
            second = self.queue(client, "/v1/messages", {**SMS, "recipient": "+12025550124"}, "range-second").json()["id"]
            page = client.get("/v1/activity/sms?limit=1", headers=A)
            self.assertEqual(len(page.json()), 1)
            self.assertEqual(page.headers["X-Total-Count"], "2")
            self.assertEqual(client.get("/v1/activity/sms?recipient=0124", headers=A).headers["X-Total-Count"], "1")
            self.assertEqual(client.get("/v1/activity/voice", headers=A).headers["X-Total-Count"], "0")
            # Another workspace never sees or counts this tenant's jobs.
            other = client.get("/v1/activity/sms", headers=B)
            self.assertEqual((other.json(), other.headers["X-Total-Count"]), ([], "0"))
            created = {item["id"]: item["created"] for item in client.get("/v1/activity/sms", headers=A).json()}
            newest, oldest = max(created.values()), min(created.values())
            with client.app.state.store.connection(True) as db:
                db.execute("UPDATE jobs SET created=? WHERE id=?", (oldest - 7200, first))
            old = client.get("/v1/activity/sms", headers=A, params={"until": oldest - 3600})
            self.assertEqual([item["id"] for item in old.json()], [first])
            self.assertEqual(old.headers["X-Total-Count"], "1")
            recent = client.get("/v1/activity/sms", headers=A, params={"since": oldest - 3600})
            self.assertEqual([item["id"] for item in recent.json()], [second])
            self.assertEqual(recent.headers["X-Total-Count"], "1")
            both = client.get("/v1/activity/sms", headers=A, params={"since": 0, "until": newest + 60})
            self.assertEqual(both.headers["X-Total-Count"], "2")
            self.assertEqual(client.get("/v1/activity/sms?since=20&until=10", headers=A).status_code, 422)
            self.assertEqual(client.get("/v1/activity/sms?since=-1", headers=A).status_code, 422)
            self.assertEqual(client.get("/v1/activity/sms?since=nan", headers=A).status_code, 422)
            self.assertEqual(client.get("/v1/activity/sms?limit=101", headers=A).status_code, 422)
            self.assertEqual(client.get("/v1/activity/sms").status_code, 401)

    def test_write_contention_is_retryable_not_a_server_error(self):
        with self.client() as client:
            self.pair(client)
            client.app.state.store.busy_timeout_seconds = 0.2
            blocker = sqlite3.connect(self.db, timeout=1)
            try:
                blocker.execute("BEGIN IMMEDIATE")
                busy = self.queue(client, "/v1/messages", SMS, "busy")
                self.assertEqual(busy.status_code, 503)
                self.assertEqual(busy.headers["Retry-After"], "1")
                self.assertNotIn("locked", busy.text)
            finally:
                blocker.rollback()
                blocker.close()
            self.assertEqual(self.queue(client, "/v1/messages", SMS, "busy").status_code, 202)

    def test_dispatch_worker_survives_a_transient_database_error(self):
        mock = lambda request: httpx.Response(200, json={"id": "ok"})
        with self.client(mock, sms_url="http://android.test", sms_user="u", sms_pass="p") as client:
            self.allow(client, "sms")
            store = client.app.state.store
            original, state = store.claim, {"failed": False}

            def flaky(channel):
                if not state["failed"]:
                    state["failed"] = True
                    raise sqlite3.OperationalError("database is locked")
                return original(channel)

            store.claim = flaky
            job = self.queue(client, "/v1/messages", {**SMS, "provider": "android"}, "recover").json()["id"]
            self.wait(client, "sms", job, "provider_accepted")
            self.assertTrue(state["failed"])
            self.assertEqual(client.get("/health").status_code, 200)

    def test_claim_skips_expired_jobs_and_drains_next_request(self):
        store = Store(self.config)
        store.initialize()
        store.consent("studio", PHONE, "sms", "test")
        expired = store.submit("studio", "sms", {**SMS, "provider": "android", "ttl": 0}, "short")["id"]
        current = store.submit("studio", "sms", {**SMS, "provider": "android", "ttl": 60}, "current")["id"]
        self.assertEqual(store.claim("sms")["id"], current)
        self.assertEqual(store.get(expired)["status"], "expired")

    def test_android_health_reports_upstream_status_and_is_isolated(self):
        responses = iter([httpx.Response(503, json={"status": "fail", "private": "filtered"}), httpx.Response(401)])

        def mock(request):
            self.assertEqual(request.url.path, "/health")
            self.assertEqual(request.method, "GET")
            return next(responses)

        with self.client(mock, sms_url="http://android.test", sms_user="app", sms_pass="secret") as client:
            endpoint = "/v1/integrations/android/health"
            self.assertEqual(client.get(endpoint, headers=B).status_code, 409)
            self.assertEqual(client.get(endpoint, headers=A).json(), {"status": "fail"})
            self.assertEqual(client.get(endpoint, headers=A).status_code, 502)

    def test_cancel_and_rate_limit(self):
        store = Store(replace(self.config, max_per_minute=1))
        store.initialize()
        payload = {**SMS, "provider": "handset", "ttl": 60}
        job = store.submit("studio", "sms", payload, "first")["id"]
        store.cancel("studio", "sms", job)
        self.assertIsNone(store.claim("sms"))
        with self.assertRaises(Problem) as error:
            store.submit("studio", "sms", payload, "second")
        self.assertEqual(error.exception.status, 429)


if __name__ == "__main__":
    unittest.main()
