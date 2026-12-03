import json
import threading
import time
import unittest
from unittest.mock import patch

import httpx
import test_gateway as suite
from httpphone import handset
from httpphone.store import Store


class IdleWorkerTests(unittest.TestCase):
    def setUp(self):
        self.fixture = suite.GatewayTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_idle_expiry_checks_do_not_reserve_writer(self):
        store = Store(self.fixture.config)
        store.initialize()
        original = store.connection
        modes = []

        def observe(write=False):
            modes.append(write)
            return original(write)

        with patch.object(store, "connection", side_effect=observe):
            handset.sweep(store)
            store.sweep_web_calls(set())
        self.assertEqual(modes, [False, False])

    def test_webhook_wakeup_happens_after_commit_and_not_after_rollback(self):
        store = Store(self.fixture.config)
        store.initialize()
        configured = Store(suite.settings(self.fixture.db, webhook_url="https://sink.test/calls",
                                          webhook_secret="unit-test-signer-secret-not-for-live-use"))
        configured.consent("studio", suite.PHONE, "voice", "fixture")
        observed = []
        configured.webhook_committed = lambda: observed.append(configured.next_webhook_due())
        with self.assertRaises(ValueError):
            with configured.connection(True) as db:
                configured.insert_job(db, "studio", "voice", {
                    "provider": "handset", "recipient": suite.PHONE, "ttl": 60,
                }, "rolled-back", "rollback-fixture", time.time())
                raise ValueError("fixture rollback")
        job = configured.submit("studio", "voice", {"provider": "handset", "recipient": suite.PHONE, "ttl": 60}, "committed")
        self.assertTrue(job["id"])
        self.assertEqual(len(observed), 1)
        self.assertIsInstance(observed[0], float)

    def test_sleeping_webhook_worker_wakes_and_retries_on_saved_deadline(self):
        seen = []
        retry = threading.Event()

        def sink(request):
            seen.append((time.monotonic(), json.loads(request.content)))
            if len(seen) > 1:
                retry.set()
            return httpx.Response(503 if len(seen) == 1 else 200)

        with patch("httpphone.store.WEBHOOK_RETRY_BASE_SECONDS", .1):
            with self.fixture.client(sink, webhook_url="https://sink.test/calls",
                                     webhook_secret="unit-test-signer-secret-not-for-live-use") as client:
                # Wait for the first sweep to discover empty queues and enter its idle wait.
                time.sleep(.15)
                code = client.post("/v1/handset/pairing-code", headers=suite.A).json()["code"]
                client.post("/v1/handset/pair", json={"code": code, "name": "Fixture"}).raise_for_status()
                self.fixture.allow(client, "voice")
                started = time.monotonic()
                response = self.fixture.queue(client, "/v1/calls", {"provider": "handset", "recipient": suite.PHONE}, "new-work")
                self.assertEqual(response.status_code, 202, response.text)
                self.assertTrue(retry.wait(3), "Committed webhook did not wake and retry")
        self.assertLess(seen[0][0] - started, 1)
        self.assertGreaterEqual(seen[1][0] - seen[0][0], .28)
        self.assertEqual(seen[0][1]["delivery_id"], seen[1][1]["delivery_id"])
        self.assertEqual(seen[1][1]["job_id"], response.json()["id"])

    def test_scheduled_dispatch_survives_restart_and_is_not_sent_early(self):
        store = Store(self.fixture.config)
        store.initialize()
        store.consent("studio", suite.PHONE, "sms", "fixture")
        deadline = time.time() + .75
        with store.connection(True) as db:
            job = store.insert_job(db, "studio", "sms", {
                **suite.SMS, "provider": "android", "ttl": 60,
            }, "future-fixture", "future-payload", time.time(), not_before=deadline)
        attempts = []

        def provider(request):
            attempts.append(time.time())
            return httpx.Response(200, json={"id": job["id"], "state": "Delivered"})

        with self.fixture.client(provider, sms_url="http://android.test", sms_user="test", sms_pass="test") as client:
            self.fixture.wait(client, "sms", job["id"], "delivered")
        self.assertEqual(len(attempts), 1)
        self.assertGreaterEqual(attempts[0], deadline)
        self.assertLess(attempts[0] - deadline, 1)
