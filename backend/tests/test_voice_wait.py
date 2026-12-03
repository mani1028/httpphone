import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import test_gateway as suite
from httpphone import handset


class VoiceWaitTests(unittest.TestCase):
    def setUp(self):
        self.fixture = suite.GatewayTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def pair_voice(self, client, admin):
        code = client.post("/v1/handset/pairing-code", headers=admin, json={
            "sms": False, "voice": True, "whatsapp": False,
        }).json()["code"]
        result = client.post("/v1/handset/pair", json={"code": code, "name": "Calls only"})
        self.assertEqual(result.status_code, 200, result.text)
        return {"Authorization": "Bearer " + result.json()["token"]}

    def test_queued_voice_wakes_correct_workspace_and_still_claims_once(self):
        first_scan = threading.Event()
        real_pull = handset.pull

        def checked(*args, **kwargs):
            result = real_pull(*args, **kwargs)
            if kwargs.get("include_route"):
                first_scan.set()
            return result

        with self.fixture.client() as client:
            phone_a = self.pair_voice(client, suite.A)
            phone_b = self.pair_voice(client, suite.B)
            self.fixture.allow(client, "voice")
            with ThreadPoolExecutor(max_workers=2) as pool, mock.patch.object(handset, "pull", checked):
                a = pool.submit(client.post, "/v1/handset/pull", headers=phone_a, json={
                    "channels": ["voice"], "wait_ms": 4000,
                })
                self.assertTrue(first_scan.wait(2))
                self.assertFalse(a.done())
                b = pool.submit(client.post, "/v1/handset/pull", headers=phone_b, json={
                    "channels": ["voice"], "wait_ms": 750,
                })
                queued = self.fixture.queue(client, "/v1/calls", {
                    "provider": "handset", "recipient": suite.PHONE,
                }, "waiting-call")
                self.assertEqual(queued.status_code, 202, queued.text)
                result = a.result(timeout=2).json()
                self.assertEqual(result["job"]["id"], queued.json()["id"])
                self.assertNotIn("_route", result)
                self.assertEqual(result["voice_wait_max_ms"], 12000)
                other = b.result(timeout=2).json()
                self.assertIsNone(other["job"])
                self.assertGreaterEqual(other["voice_waited_ms"], 680)
            again = client.post("/v1/handset/pull", headers=phone_a, json={"channels": ["voice"]})
            self.assertIsNone(again.json()["job"])

    def test_legacy_poll_is_immediate_and_mixed_mode_does_not_wait(self):
        with self.fixture.client() as client:
            code = client.post("/v1/handset/pairing-code", headers=suite.A).json()["code"]
            token = client.post("/v1/handset/pair", json={"code": code, "name": "Mixed"}).json()["token"]
            auth = {"Authorization": "Bearer " + token}
            for body in ({"channels": ["voice"]}, {"channels": ["voice"], "wait_ms": 1000}):
                response = client.post("/v1/handset/pull", headers=auth, json=body)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["voice_waited_ms"], 0)
                self.assertIn("sms", response.json()["enabled_channels"])
