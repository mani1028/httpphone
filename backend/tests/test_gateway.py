import asyncio
import base64
import hmac
import json
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event
from urllib.parse import urlencode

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


def settings(db, **overrides):
    base = Settings(
        db=db, bootstrap={"studio": ADMIN, "other": OTHER}, live_workspace="studio",
        cloud_workspaces=frozenset(["studio"]),
        sms_url="", sms_user="", sms_pass="", plivo_id="", plivo_token="", plivo_from="", public_url="",
        agent_url="", agent_token="", agent_media_host="", webhook_url="", webhook_secret="", max_per_minute=50,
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

    def test_simulation_and_idempotency(self):
        with self.client() as client:
            self.assertEqual(client.get("/health").json(), {"status": "ok"})
            self.assertEqual(client.get("/v1/status").status_code, 401)
            response = self.queue(client, "/v1/messages", SMS, "request-1")
            self.assertEqual(response.status_code, 202)
            job = response.json()["id"]
            result = self.wait(client, "sms", job, "delivered")
            self.assertEqual([event["status"] for event in result["events"]],
                             ["queued", "dispatching", "sent", "delivered"])
            self.assertEqual(self.queue(client, "/v1/messages", SMS, "request-1").json()["id"], job)
            self.assertEqual(self.queue(client, "/v1/messages", {**SMS, "text": "changed"}, "request-1").status_code, 409)
            self.assertEqual(client.get(f"/v1/activity/sms/{job}", headers=B).status_code, 404)
            call = self.queue(client, "/v1/calls", {"recipient": PHONE}, "request-2")
            self.assertEqual(call.status_code, 202)
            self.wait(client, "voice", call.json()["id"], "completed")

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

    def test_plivo_agent_and_signed_callbacks(self):
        requests = []

        def mock(request):
            requests.append((request.method, request.url.host, json.loads(request.content) if request.content else {}))
            if request.url.host == "agent.test":
                return httpx.Response(200, json={"media_url": "wss://media.test/session?a=x&b=4"})
            if request.method == "DELETE":
                return httpx.Response(204)
            return httpx.Response(201, json={"request_uuid": "provider-ref"})

        config = {"plivo_id": "PLIVOID", "plivo_from": PHONE, "plivo_token": "plivo-api-token",
                  "public_url": "https://connect.test", "agent_url": "https://agent.test/session",
                  "agent_token": "agent-secret", "agent_media_host": "media.test"}
        with self.client(mock, **config) as client:
            self.allow(client, "voice")
            called = self.queue(client, "/v1/calls", {"recipient": PHONE, "provider": "plivo", "agent": "lakshmi"}, "call")
            job = called.json()["id"]
            self.wait(client, "voice", job, "provider_accepted")

            def callback(event, signed=True, **payload):
                query = urlencode({"CallUUID": "call-uuid-123", **payload})
                path = f"/v1/plivo/{job}/{event}?{query}"
                nonce = "test-nonce"
                url = config["public_url"] + path
                expected = hmac.digest(config["plivo_token"].encode(), f"GET{url}{nonce}".encode(), "sha256")
                headers = {"X-Plivo-Signature-V3-Nonce": nonce,
                           "X-Plivo-Signature-V3": base64.b64encode(expected).decode() if signed else "bad"}
                return client.get(path, headers=headers)

            self.assertEqual(callback("answer", signed=False).status_code, 403)
            self.assertEqual(callback("ring").status_code, 204)
            answer = callback("answer")
            self.assertIn('bidirectional="true"', answer.text)
            self.assertIn("wss://media.test/session?a=x&amp;b=4", answer.text)
            self.assertEqual(client.post(f"/v1/calls/{job}/end", headers=A).status_code, 202)
            self.assertEqual(callback("hangup", CallStatus="completed").status_code, 204)
            self.wait(client, "voice", job, "completed")
            self.assertIn("<Hangup", callback("answer").text)
        self.assertEqual([request[1] for request in requests], ["agent.test", "api.plivo.com", "api.plivo.com"])
        self.assertEqual(requests[0][2]["agent_id"], "lakshmi")

    def test_empty_agent_media_host_never_dials(self):
        requests = []

        def mock(request):
            requests.append(request.url.host)
            return httpx.Response(200, json={"media_url": "wss://unapproved.test/media"})

        with self.client(mock, plivo_id="ID", plivo_from=PHONE, plivo_token="token",
                         public_url="https://connect.test", agent_url="https://agent.test/session",
                         agent_token="agent-secret", agent_media_host="approved.test") as client:
            self.allow(client, "voice")
            response = self.queue(client, "/v1/calls", {"recipient": PHONE, "provider": "plivo", "agent": "lakshmi"}, "call")
            self.wait(client, "voice", response.json()["id"], "failed")
        self.assertEqual(requests, ["agent.test"])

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
        payload = {**SMS, "provider": "simulator", "ttl": 60}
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
            first = self.queue(client, "/v1/messages", SMS, "first").json()["id"]
            second = self.queue(client, "/v1/messages", {**SMS, "recipient": "+12025550124"}, "second").json()["id"]
            self.wait(client, "sms", first, "delivered")
            self.wait(client, "sms", second, "delivered")
            client.put("/v1/settings", headers=A, json={"sms": False, "voice": True})
            result = client.get("/v1/activity/sms", headers=A, params={
                "recipient": "0123", "status": "delivered", "provider": "simulator",
            })
            self.assertEqual([record["id"] for record in result.json()], [first])
            self.assertEqual(client.get("/v1/activity/sms?status=invalid", headers=A).status_code, 422)
            self.assertEqual(client.get("/v1/activity/sms?limit=1&offset=1", headers=A).json()[0]["id"], first)
            self.assertEqual(client.get("/v1/metrics", headers=A).json()["activity"][0]["count"], 2)
            self.assertEqual(client.get("/v1/metrics", headers=B).json()["activity"], [])

    def test_history_total_and_date_range_are_tenant_scoped_and_bounded(self):
        with self.client() as client:
            first = self.queue(client, "/v1/messages", SMS, "range-first").json()["id"]
            second = self.queue(client, "/v1/messages", {**SMS, "recipient": "+12025550124"}, "range-second").json()["id"]
            self.wait(client, "sms", first, "delivered")
            self.wait(client, "sms", second, "delivered")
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
        with self.client() as client:
            store = client.app.state.store
            original, state = store.claim, {"failed": False}

            def flaky(channel):
                if not state["failed"]:
                    state["failed"] = True
                    raise sqlite3.OperationalError("database is locked")
                return original(channel)

            store.claim = flaky
            job = self.queue(client, "/v1/messages", SMS, "recover").json()["id"]
            self.wait(client, "sms", job, "delivered")
            self.assertTrue(state["failed"])
            self.assertEqual(client.get("/health").status_code, 200)

    def test_claim_skips_expired_jobs_and_drains_next_request(self):
        store = Store(self.config)
        store.initialize()
        expired = store.submit("studio", "sms", {**SMS, "provider": "simulator", "ttl": 0}, "short")["id"]
        current = store.submit("studio", "sms", {**SMS, "provider": "simulator", "ttl": 60}, "current")["id"]
        self.assertEqual(store.claim("sms")["id"], current)
        self.assertEqual(store.get(expired)["status"], "expired")

    def test_pause_during_agent_session_prevents_dial(self):
        entered, release = Event(), Event()
        outbound = []

        async def mock(request):
            outbound.append(request.url.host)
            if request.url.host == "agents.test":
                entered.set()
                await asyncio.to_thread(release.wait, 2)
                return httpx.Response(200, json={"media_url": "wss://media.test/session"})
            return httpx.Response(201, json={"request_uuid": "reference"})

        with self.client(mock, plivo_id="ID", plivo_from=PHONE, plivo_token="token",
                         public_url="https://connect.test", agent_url="https://agents.test/session",
                         agent_token="secret", agent_media_host="media.test") as client:
            self.allow(client, "voice")
            response = self.queue(client, "/v1/calls", {"recipient": PHONE, "agent": "lakshmi", "provider": "plivo"}, "pause")
            try:
                self.assertTrue(entered.wait(2))
                client.put("/v1/settings", headers=A, json={"voice": False, "sms": True})
            finally:
                release.set()
            timeline = self.wait(client, "voice", response.json()["id"], "cancelled")
            self.assertFalse(timeline["can_end"])
        self.assertEqual(outbound, ["agents.test"])

    def test_plivo_request_can_be_cancelled_before_ringing(self):
        paths = []

        def mock(request):
            paths.append(request.url.path)
            if request.method == "DELETE":
                return httpx.Response(204)
            return httpx.Response(201, json={"request_uuid": "pending-request"})

        with self.client(mock, plivo_id="ID", plivo_from=PHONE, plivo_token="token",
                         public_url="https://connect.test") as client:
            self.allow(client, "voice")
            job = self.queue(client, "/v1/calls", {"recipient": PHONE, "provider": "plivo"}, "end").json()["id"]
            self.assertTrue(self.wait(client, "voice", job, "provider_accepted")["can_end"])
            self.assertEqual(client.post(f"/v1/calls/{job}/end", headers=B).status_code, 404)
            self.assertEqual(client.post(f"/v1/calls/{job}/end", headers=A).status_code, 202)
        self.assertEqual(paths, ["/v1/Account/ID/Call/", "/v1/Account/ID/Request/pending-request/"])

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
        payload = {**SMS, "provider": "simulator", "ttl": 60}
        job = store.submit("studio", "sms", payload, "first")["id"]
        store.cancel("studio", "sms", job)
        self.assertIsNone(store.claim("sms"))
        with self.assertRaises(Problem) as error:
            store.submit("studio", "sms", payload, "second")
        self.assertEqual(error.exception.status, 429)


if __name__ == "__main__":
    unittest.main()
