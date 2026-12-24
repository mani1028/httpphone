"""Handset bridge readiness for dev SIM voice."""

import unittest

import test_gateway as gateway

from httpphone import handset
from httpphone.store import Store


class BridgeHealthTests(unittest.TestCase):
    def test_pull_stores_bridge_health_and_echoes_in_response(self):
        fixture = gateway.GatewayTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with fixture.client() as client:
            phone_token = fixture.pair(client, name="bridge-phone")
            result = client.post(
                "/v1/handset/pull",
                headers=phone_token,
                json={"bridge_cellular_ready": False, "bridge_detail": "Shizuku not running"},
            )
            self.assertEqual(result.status_code, 200)
            health = result.json().get("bridge_health")
            self.assertIsNotNone(health)
            self.assertFalse(health["cellular_ready"])
            self.assertIn("Shizuku", health["detail"])
            store = Store(gateway.settings(fixture.db))
            issue = handset.sim_bridge_phone_issue(store, "studio")
            self.assertIn("Shizuku", issue)

    def test_sim_bridge_phone_issue_when_bridge_not_reported(self):
        fixture = gateway.GatewayTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with fixture.client() as client:
            phone = fixture.pair(client)
            client.post("/v1/handset/pull", headers=phone)
        store = Store(gateway.settings(fixture.db))
        self.assertIn("bridge status", handset.sim_bridge_phone_issue(store, "studio"))

    def test_status_lists_bridge_fields_on_phones(self):
        fixture = gateway.GatewayTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with fixture.client() as client:
            phone_token = fixture.pair(client, name="voice-phone")
            client.post(
                "/v1/handset/pull",
                headers=phone_token,
                json={"channels": ["voice"], "bridge_cellular_ready": True, "bridge_detail": "Gateway ready"},
            )
            connections = client.get("/api/v1/connections", headers=gateway.A).json()
            phone = next(p for p in connections["phones"] if p["name"] == "voice-phone")
            self.assertTrue(phone.get("bridge_cellular_ready"))
            self.assertEqual(phone.get("bridge_detail"), "Gateway ready")

    def test_status_capabilities_dev_sim_voice(self):
        fixture = gateway.GatewayTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        audio_port, ari_port = gateway.distinct_tcp_ports()
        with fixture.client(
            sim_sip_audio_port=audio_port,
            sim_sip_ari_port=ari_port,
            sim_sip_numbers=(gateway.PHONE,),
        ) as client:
            status = client.get("/v1/status", headers=gateway.A).json()
            self.assertTrue(status["capabilities"]["dev_sim_voice"])
            self.assertFalse(status["capabilities"]["sim_bridge_handset_ready"])
            phone = fixture.pair(client, name="cap-phone")
            client.post("/v1/handset/pull", headers=phone, json={"channels": ["voice"]})
            status = client.get("/v1/status", headers=gateway.A).json()
            self.assertFalse(status["capabilities"]["sim_bridge_handset_ready"])
            client.post(
                "/v1/handset/pull",
                headers=phone,
                json={"channels": ["voice"], "bridge_cellular_ready": True, "bridge_detail": "ready"},
            )
            status = client.get("/v1/status", headers=gateway.A).json()
            self.assertTrue(status["capabilities"]["sim_bridge_handset_ready"])


if __name__ == "__main__":
    unittest.main()