import unittest

from tests.test_gateway import GatewayTests, A, PHONE


class LabApiTests(unittest.TestCase):
    def setUp(self):
        self._fixture = GatewayTests()
        self._fixture.setUp()
        self.addCleanup(self._fixture.tearDown if hasattr(self._fixture, "tearDown") else lambda: None)

    def client(self, **kwargs):
        return self._fixture.client(**kwargs)

    def pair(self, client, **kwargs):
        return self._fixture.pair(client, **kwargs)
    def test_lab_summary_and_run(self):
        with self.client() as client:
            summary = client.get("/v1/lab/summary", headers=A)
            self.assertEqual(summary.status_code, 200)
            body = summary.json()
            self.assertIn("website_url", body)
            self.assertIn("portal_url", body)
            run = client.post("/v1/lab/run", headers=A, json={})
            self.assertEqual(run.status_code, 200)
            report = run.json()
            self.assertIn("checks", report)
            self.assertIsInstance(report["checks"], list)
            self.assertTrue(report.get("passed"), report.get("checks"))
            ids = {row["id"] for row in report["checks"]}
            self.assertIn("gateway", ids)
            self.assertIn("handset_voice", ids)
            self.assertNotIn("voice_engine", ids)

    def test_handset_test_call_without_sim_bridge(self):
        with self.client() as client:
            phone = self.pair(client)
            client.put(
                "/v1/consent",
                json={"recipient": PHONE, "channel": "voice", "evidence": "test"},
                headers=A,
            )
            response = client.post(
                "/v1/handset/test-call",
                headers={**phone, "Idempotency-Key": "handset-lab-1"},
                json={"recipient": PHONE, "provider": "handset"},
            )
            self.assertEqual(response.status_code, 202)


if __name__ == "__main__":
    unittest.main()