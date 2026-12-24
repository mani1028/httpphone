import unittest

from fastapi.testclient import TestClient

from httpphone.main import create_app
from httpphone.store import Store
import test_gateway as gateway
from test_gateway import A, B, PHONE, settings

INDIA = "+919876543210"
SECOND = "+919876543211"


class BusinessTests(unittest.TestCase):
    def setUp(self):
        self.fixture = gateway.GatewayTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.db = self.fixture.db

    def pair(self, client):
        code = client.post("/v1/handset/pairing-code", headers=A).json()["code"]
        token = client.post("/v1/handset/pair", json={"code": code, "name": "OTP Phone"}).json()["token"]
        return {"Authorization": f"Bearer {token}"}

    def issue(self, client, recipient=PHONE, provider="handset", idem="otp-1", auth=A):
        return client.post("/v1/otp", headers={**auth, "Idempotency-Key": idem},
                           json={"recipient": recipient, "provider": provider, "purpose": "checkout"})

    def test_otp_permission_limits_replay_and_live_verification(self):
        from httpphone.business import otp_code
        with self.fixture.client() as client:
            phone = self.pair(client)
            token = client.post("/v1/api-keys", headers=A, json={"name": "website", "scope": "otp"}).json()["token"]
            auth = {"Authorization": f"Bearer {token}"}
            self.assertEqual(client.get("/v1/activity/sms", headers=auth).status_code, 403)
            self.assertEqual(client.get("/v1/campaigns", headers=auth).status_code, 403)
            challenge = self.issue(client, auth=auth).json()
            self.assertNotIn("code", challenge)
            self.assertEqual(challenge["id"], self.issue(client, auth=auth).json()["id"])
            self.assertEqual(self.issue(client, idem="new-key", auth=auth).status_code, 429)
            pulled = client.post("/v1/handset/pull", headers=phone).json()["job"]
            self.assertEqual(pulled["id"], challenge["id"])
            client.post(f"/v1/handset/jobs/{challenge['id']}/result", headers=phone, json={"status": "sent"}).raise_for_status()
            code = otp_code(client.app.state.store.settings, challenge["id"], "handset")
            path = f"/v1/otp/{challenge['id']}/verify"
            self.assertEqual(client.post(path, headers=B, json={"code": code}).status_code, 404)
            self.assertEqual(client.post(path, headers=auth, json={"code": code}).json(),
                             {"verified": True, "recipient": PHONE, "purpose": "checkout", "mode": "live"})
            self.assertEqual(client.post(path, headers=auth, json={"code": code}).status_code, 409)

    def test_otp_wrong_attempts_lock_challenge(self):
        with self.fixture.client() as client:
            phone = self.pair(client)
            challenge = self.issue(client).json()["id"]
            client.post("/v1/handset/pull", headers=phone).raise_for_status()
            client.post(f"/v1/handset/jobs/{challenge}/result", headers=phone, json={"status": "sent"}).raise_for_status()
            path = f"/v1/otp/{challenge}/verify"
            for _ in range(5):
                self.assertEqual(client.post(path, headers=A, json={"code": "123000"}).json(), {"verified": False})
            self.assertEqual(client.post(path, headers=A, json={"code": "123456"}).status_code, 409)
            self.assertEqual(client.get(f"/v1/otp/{challenge}", headers=A).json()["state"], "locked")

    def test_campaign_requires_opt_in_and_does_not_duplicate_launch(self):
        with self.fixture.client() as client:
            draft = client.post("/v1/campaigns", headers=A, json={
                "name": "Test", "channel": "sms", "text": "Example", "recipients": [INDIA, INDIA, SECOND],
            }).json()
            endpoint = f"/v1/campaigns/{draft['id']}"
            self.assertEqual(draft["recipients"], [INDIA, SECOND])
            self.assertEqual(client.post(endpoint + "/launch", headers=A).status_code, 409)
            self.assertEqual(client.get(endpoint, headers=B).status_code, 404)
            for number in (INDIA, SECOND):
                self.assertEqual(client.put("/v1/marketing-consent", headers=A, json={
                    "recipient": number, "channel": "sms", "allowed": True, "evidence": "test record",
                }).status_code, 204)
            self.assertEqual(client.post(endpoint + "/launch", headers=A).status_code, 202)
            self.assertEqual(client.post(endpoint + "/launch", headers=A).status_code, 202)
            self.assertEqual(sum(client.get(endpoint, headers=A).json()["totals"].values()), 2)
            self.assertEqual(client.post(endpoint + "/stop", headers=A).json()["state"], "stopped")
            self.assertEqual(client.post(endpoint + "/launch", headers=A).status_code, 409)

    def test_opt_out_key_cannot_launch_or_grant_consent(self):
        with self.fixture.client() as client:
            token = client.post("/v1/api-keys", headers=A, json={"name": "Preference page", "scope": "optout"}).json()["token"]
            auth = {"Authorization": f"Bearer {token}"}
            payload = {"recipient": INDIA, "channel": "sms", "evidence": "Customer preference page"}
            self.assertEqual(client.put("/v1/marketing-consent", headers=auth, json={**payload, "allowed": True}).status_code, 403)
            self.assertEqual(client.get("/v1/campaigns", headers=auth).status_code, 403)
            self.assertEqual(client.put("/v1/marketing-opt-out", headers=auth, json=payload).status_code, 204)
            self.assertEqual(client.get("/v1/marketing-consent", headers=A).json()[0]["allowed"], 0)

    def test_campaign_checks_opt_out_at_dispatch(self):
        from httpphone.business import campaign_create, campaign_launch, save_marketing

        store = Store(settings(self.db))
        store.initialize()
        data = {"recipient": INDIA, "channel": "sms", "allowed": True, "evidence": "approval"}
        save_marketing(store, "studio", data)
        draft = campaign_create(store, "studio", {"name": "Test", "channel": "sms", "provider": "android",
                                                  "text": "Demo", "recipients": [INDIA]})
        campaign_launch(store, "studio", draft["id"])
        save_marketing(store, "studio", {**data, "allowed": False})
        self.assertIsNone(store.claim("sms"))
        self.assertEqual(store.history("studio", "sms", 10, 0)[0]["status"], "cancelled")

    def test_removed_workspace_access(self):
        with self.fixture.client() as client:
            token = client.post("/v1/api-keys", headers=A, json={"name": "old", "scope": "read"}).json()["token"]
        config = settings(self.db, bootstrap={"other": "other"}, live_workspace="")
        with TestClient(create_app(config)) as client:
            self.assertEqual(client.get("/v1/status", headers={"Authorization": f"Bearer {token}"}).status_code, 401)

    def test_removed_providers_cannot_send_and_legacy_jobs_keep_their_history(self):
        store = Store(settings(self.db))
        store.initialize()
        store.consent("studio", PHONE, "voice", "test")
        store.consent("studio", INDIA, "sms", "test")
        queued = store.submit("studio", "sms", {"recipient": INDIA, "provider": "msg91", "ttl": 60}, "old-sms")
        call = store.submit("studio", "voice", {"recipient": PHONE, "provider": "plivo", "ttl": 60}, "old-call")
        store.claim("voice")
        store.transition(call["id"], "provider_accepted", "accepted")
        with self.fixture.client() as client:
            status = client.get("/v1/status", headers=A).json()
            self.assertEqual(set(status["providers"]), {"android", "handset", "web"})
            for endpoint, payload in (
                ("calls", {"recipient": PHONE, "provider": "plivo"}),
                ("messages", {"recipient": INDIA, "provider": "msg91", "text": "Test"}),
                ("messages", {"recipient": INDIA, "provider": "simulator", "text": "Test"}),
                ("whatsapp/messages", {"recipient": INDIA, "provider": "msg91_whatsapp", "text": "Test"}),
                ("otp", {"recipient": INDIA, "provider": "msg91", "purpose": "login"}),
            ):
                response = client.post(f"/v1/{endpoint}", headers={**A, "Idempotency-Key": "old-route"}, json=payload)
                self.assertEqual(response.status_code, 422)
            self.assertEqual(client.post("/v1/msg91/delivery", json={}).status_code, 404)
            self.assertEqual(client.get(f"/v1/plivo/{call['id']}/answer").status_code, 404)
            self.assertEqual(store.get(queued["id"])["status"], "cancelled")
            self.assertEqual(store.get(call["id"])["status"], "unknown")
            self.assertEqual(len(client.get("/v1/activity/voice?provider=plivo", headers=A).json()), 1)


if __name__ == "__main__":
    unittest.main()
