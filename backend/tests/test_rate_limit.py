"""One sending limit: configured per workspace, enforced by the gateway, followed by the paired phone."""

import sqlite3
import unittest

import test_gateway as suite
from httpphone.handset import SMS_PHONE_CEILING


class RateLimitTests(unittest.TestCase):
    def setUp(self):
        fixture = suite.GatewayTests()
        fixture.setUp()
        self.fixture = fixture
        self.addCleanup(fixture.doCleanups)

    def send(self, client, key, auth=suite.A):
        return self.fixture.queue(client, "/v1/messages", suite.SMS, key, auth)

    def pair(self, client):
        code = client.post("/v1/handset/pairing-code", headers=suite.A).json()["code"]
        response = client.post("/v1/handset/pair", json={"code": code, "name": "Test Android"})
        return {"Authorization": "Bearer " + response.json()["token"]}

    def test_default_comes_from_the_environment_and_is_reported(self):
        with self.fixture.client(max_per_minute=7) as client:
            status = client.get("/v1/status", headers=suite.A).json()
            self.assertEqual(
                (status["limit_per_minute"], status["limit_default"], status["limit_max"], status["limit_used"]),
                (7, 7, 120, 0),
            )
            self.assertEqual((status["phone_sms_per_minute"], status["phone_sms_ceiling"]), (7, SMS_PHONE_CEILING))

    def test_admin_override_is_enforced_and_can_be_reset(self):
        with self.fixture.client(max_per_minute=50) as client:
            self.pair(client)
            saved = client.put("/v1/settings", headers=suite.A, json={"sms": True, "voice": True, "limit_per_minute": 2})
            self.assertEqual(saved.json(), {"sms": True, "voice": True, "whatsapp": True, "limit_per_minute": 2})
            self.assertEqual(client.get("/v1/status", headers=suite.A).json()["limit_per_minute"], 2)
            self.assertEqual(self.send(client, "one").status_code, 202)
            self.assertEqual(self.send(client, "two").status_code, 202)
            blocked = self.send(client, "three")
            self.assertEqual(blocked.status_code, 429)
            self.assertIn("2 per minute", blocked.json()["detail"])
            self.assertTrue(1 <= int(blocked.headers["Retry-After"]) <= 60)
            self.assertEqual(client.get("/v1/status", headers=suite.A).json()["limit_used"], 2)
            # An identical retry of an accepted request is still answered, not counted again.
            self.assertEqual(self.send(client, "one").status_code, 202)
            # None restores the gateway default.
            reset = client.put("/v1/settings", headers=suite.A, json={"sms": True, "voice": True, "limit_per_minute": None})
            self.assertEqual(reset.json()["limit_per_minute"], 50)
            self.assertEqual(self.send(client, "three").status_code, 202)

    def test_override_is_kept_when_only_the_service_switches_change(self):
        with self.fixture.client() as client:
            client.put("/v1/settings", headers=suite.A, json={"sms": True, "voice": True, "limit_per_minute": 9})
            saved = client.put("/v1/settings", headers=suite.A, json={"sms": False, "voice": True})
            self.assertEqual(saved.json(), {"sms": False, "voice": True, "whatsapp": True, "limit_per_minute": 9})

    def test_override_is_validated_and_workspace_scoped(self):
        with self.fixture.client() as client:
            for value in (0, -1, 121, "many", 1.5):
                response = client.put("/v1/settings", headers=suite.A,
                                      json={"sms": True, "voice": True, "limit_per_minute": value})
                self.assertEqual(response.status_code, 422, value)
            client.put("/v1/settings", headers=suite.A, json={"sms": True, "voice": True, "limit_per_minute": 3})
            self.assertEqual(client.get("/v1/status", headers=suite.B).json()["limit_per_minute"], 50)
            key = client.post("/v1/api-keys", headers=suite.A, json={"name": "app", "scope": "dispatch"}).json()["token"]
            denied = client.put("/v1/settings", headers={"Authorization": f"Bearer {key}"},
                                json={"sms": True, "voice": True, "limit_per_minute": 100})
            self.assertEqual(denied.status_code, 403)

    def test_one_workspace_cannot_exhaust_another(self):
        with self.fixture.client() as client:
            self.pair(client)
            other_code = client.post("/v1/handset/pairing-code", headers=suite.B).json()["code"]
            client.post("/v1/handset/pair", json={"code": other_code, "name": "Other"})
            client.put("/v1/settings", headers=suite.A, json={"sms": True, "voice": True, "limit_per_minute": 1})
            self.assertEqual(self.send(client, "a1").status_code, 202)
            self.assertEqual(self.send(client, "a2").status_code, 429)
            self.assertEqual(self.send(client, "b1", suite.B).status_code, 202)

    def test_phone_follows_the_website_limit_up_to_the_android_ceiling(self):
        with self.fixture.client() as client:
            auth = self.pair(client)
            self.assertEqual(client.post("/v1/handset/pull", headers=auth).json()["sms_per_minute"], SMS_PHONE_CEILING)
            for limit, expected in ((10, 10), (SMS_PHONE_CEILING, SMS_PHONE_CEILING), (120, SMS_PHONE_CEILING)):
                client.put("/v1/settings", headers=suite.A, json={"sms": True, "voice": True, "limit_per_minute": limit})
                self.assertEqual(client.post("/v1/handset/pull", headers=auth).json()["sms_per_minute"], expected)
                self.assertEqual(client.get("/v1/status", headers=suite.A).json()["phone_sms_per_minute"], expected)

    def test_a_change_on_the_phone_is_the_website_limit_and_vice_versa(self):
        with self.fixture.client(max_per_minute=15) as client:
            phone = self.pair(client)
            changed = client.post("/v1/handset/limit", headers=phone, json={"limit_per_minute": 20})
            self.assertEqual(changed.json(), {"limit_per_minute": 20, "sms_per_minute": 20})
            status = client.get("/v1/status", headers=suite.A).json()
            self.assertEqual((status["limit_per_minute"], status["phone_sms_per_minute"]), (20, 20))
            # The same number is enforced on the API.
            for index in range(20):
                self.assertEqual(self.send(client, f"s{index}").status_code, 202)
            self.assertEqual(self.send(client, "over").status_code, 429)
            # An admin change in the portal reaches the phone on its next pull.
            client.put("/v1/settings", headers=suite.A, json={"sms": True, "voice": True, "limit_per_minute": 8})
            pulled = client.post("/v1/handset/pull", headers=phone).json()
            self.assertEqual((pulled["sms_per_minute"], pulled["limit_per_minute"]), (8, 8))
            # Setting the default from the phone clears the override, so a changed default still applies later.
            client.post("/v1/handset/limit", headers=phone, json={"limit_per_minute": 15})
            self.assertEqual(client.get("/v1/status", headers=suite.A).json()["limit_per_minute"], 15)
            self.assertEqual(self.rows_limit(), None)
            entries = client.get("/v1/audit", headers=suite.A).json()
            self.assertTrue(any(e["actor"].startswith("phone:") and e["action"] == "settings.update" for e in entries))

    def rows_limit(self):
        with sqlite3.connect(self.fixture.db) as db:
            return db.execute("SELECT limit_per_minute FROM preferences WHERE workspace='studio'").fetchone()[0]

    def test_phone_limit_is_bounded_authenticated_and_workspace_scoped(self):
        with self.fixture.client(max_per_minute=15) as client:
            phone = self.pair(client)
            for value in (0, -3, SMS_PHONE_CEILING + 1, 120, "lots", 2.5):
                bad = client.post("/v1/handset/limit", headers=phone, json={"limit_per_minute": value})
                self.assertEqual(bad.status_code, 422, value)
            self.assertEqual(client.post("/v1/handset/limit", json={"limit_per_minute": 5}).status_code, 401)
            self.assertEqual(client.post("/v1/handset/limit", headers=suite.A, json={"limit_per_minute": 5}).status_code, 401)
            self.assertEqual(client.get("/v1/status", headers=suite.A).json()["limit_per_minute"], 15)
            # A phone paired to workspace B changes B's limit and leaves A's alone.
            code = client.post("/v1/handset/pairing-code", headers=suite.B).json()["code"]
            token = client.post("/v1/handset/pair", json={"code": code, "name": "B phone"}).json()["token"]
            other = {"Authorization": "Bearer " + token}
            client.post("/v1/handset/limit", headers=other, json={"limit_per_minute": 5})
            self.assertEqual(client.get("/v1/status", headers=suite.B).json()["limit_per_minute"], 5)
            self.assertEqual(client.get("/v1/status", headers=suite.A).json()["limit_per_minute"], 15)
            # An unpaired phone loses the ability immediately.
            client.delete("/v1/handset", headers=suite.A)
            self.assertEqual(client.post("/v1/handset/limit", headers=phone, json={"limit_per_minute": 9}).status_code, 401)

    def test_existing_databases_gain_the_column_without_losing_settings(self):
        with self.fixture.client() as client:
            client.put("/v1/settings", headers=suite.A, json={"sms": False, "voice": True})
        with sqlite3.connect(self.fixture.db) as db:
            db.executescript("""
                ALTER TABLE preferences RENAME TO old_preferences;
                CREATE TABLE preferences (workspace TEXT PRIMARY KEY, sms INTEGER NOT NULL, voice INTEGER NOT NULL);
                INSERT INTO preferences SELECT workspace, sms, voice FROM old_preferences;
                DROP TABLE old_preferences;
            """)
        with self.fixture.client() as client:
            status = client.get("/v1/status", headers=suite.A).json()
            self.assertEqual(status["services"], {"sms": False, "voice": True, "whatsapp": True})
            self.assertEqual(status["limit_per_minute"], 50)
            saved = client.put("/v1/settings", headers=suite.A, json={"sms": True, "voice": True, "limit_per_minute": 4})
            self.assertEqual(saved.json()["limit_per_minute"], 4)


if __name__ == "__main__":
    unittest.main()
