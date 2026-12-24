"""Composite voice readiness API."""

import unittest

import test_gateway as gateway

from httpphone import voice_readiness


class VoiceReadinessTests(unittest.TestCase):
    def test_lightweight_pull_includes_checks(self):
        fixture = gateway.GatewayTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        audio_port, ari_port = gateway.distinct_tcp_ports()
        with fixture.client(
            sim_sip_audio_port=audio_port,
            sim_sip_ari_port=ari_port,
            sim_sip_numbers=(gateway.PHONE,),
        ) as client:
            phone = fixture.pair(client, name="vr-phone")
            pull = client.post(
                "/v1/handset/pull",
                headers=phone,
                json={"channels": ["voice"], "bridge_cellular_ready": True, "bridge_detail": "ok"},
            ).json()
            body = pull.get("voice_readiness")
            self.assertIsNotNone(body)
            self.assertIn("checks", body)
            ids = {row["id"] for row in body["checks"]}
            self.assertIn("server_sim_route", ids)

    def test_handset_voice_readiness_endpoint(self):
        fixture = gateway.GatewayTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with fixture.client() as client:
            phone = fixture.pair(client)
            resp = client.get("/v1/handset/voice-readiness", headers=phone)
            self.assertEqual(resp.status_code, 200)
            self.assertIn("ready", resp.json())
            self.assertIn("checks", resp.json())

    def test_workspace_voice_readiness_requires_dispatch(self):
        fixture = gateway.GatewayTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with fixture.client() as client:
            read_key = client.post("/v1/api-keys", headers=gateway.A, json={"name": "read", "scope": "read"}).json()["token"]
            denied = client.get("/v1/voice-readiness", headers={"Authorization": f"Bearer {read_key}"})
            self.assertEqual(denied.status_code, 403)
            ok = client.get("/v1/voice-readiness", headers=gateway.A)
            self.assertEqual(ok.status_code, 200)
            self.assertIn("checks", ok.json())

    def test_compose_ready_flag(self):
        checks = [
            voice_readiness._check("a", "A", True),
            voice_readiness._check("b", "B", False, "fix b"),
        ]
        body = voice_readiness.compose(checks)
        self.assertFalse(body["ready"])


if __name__ == "__main__":
    unittest.main()