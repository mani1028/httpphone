import base64
import hmac
import json
import time
import unittest
from urllib.parse import urlencode

import httpx
from fastapi.testclient import TestClient

from httpphone.main import create_app
from httpphone.store import Store
import test_gateway as gateway
from test_gateway import A, B, PHONE, settings

INDIA = "+919876543210"
SECOND = "+919876543211"
HOOK = "mock-secret-header-for-integration-test"
CLOUD = dict(msg91_key="test-key", msg91_service="service-template", msg91_otp="otp-template",
             msg91_promo="promo-template", msg91_webhook_secret=HOOK, otp_secret="test-secret-of-at-least-32-characters")
WHATSAPP = dict(
    **CLOUD,
    msg91_whatsapp_number="919876543210",
    msg91_whatsapp_otp_name="common_otp",
    msg91_whatsapp_otp_namespace="test-ns",
    msg91_whatsapp_promo_name="promo_wa",
    msg91_whatsapp_promo_namespace="test-ns",
    msg91_whatsapp_service_name="service_wa",
    msg91_whatsapp_service_namespace="test-ns",
)


class BusinessTests(unittest.TestCase):
    def setUp(self):
        self.fixture = gateway.GatewayTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.db = self.fixture.db

    def issue(self, client, recipient=PHONE, provider="simulator", idem="otp-1", auth=A):
        return client.post("/v1/otp", headers={**auth, "Idempotency-Key": idem},
                           json={"recipient": recipient, "provider": provider, "purpose": "checkout"})

    def test_otp_permission_limits_replay_and_simulator_separation(self):
        with self.fixture.client() as client:
            token = client.post("/v1/api-keys", headers=A, json={"name": "website", "scope": "otp"}).json()["token"]
            auth = {"Authorization": f"Bearer {token}"}
            self.assertEqual(client.get("/v1/activity/sms", headers=auth).status_code, 403)
            self.assertEqual(client.get("/v1/campaigns", headers=auth).status_code, 403)
            challenge = self.issue(client, auth=auth).json()
            self.assertNotIn("code", challenge)
            self.assertEqual(challenge["id"], self.issue(client, auth=auth).json()["id"])
            self.assertEqual(self.issue(client, idem="new-key", auth=auth).status_code, 429)
            self.fixture.wait(client, "sms", challenge["id"], "delivered")
            path = f"/v1/otp/{challenge['id']}/verify"
            self.assertEqual(client.post(path, headers=B, json={"code": "123456"}).status_code, 404)
            self.assertEqual(client.post(path, headers=auth, json={"code": "123456"}).json(),
                             {"verified": False, "simulation_passed": True})
            self.assertEqual(client.post(path, headers=auth, json={"code": "123456"}).status_code, 409)

    def test_otp_wrong_attempts_lock_challenge(self):
        with self.fixture.client() as client:
            challenge = self.issue(client).json()["id"]
            self.fixture.wait(client, "sms", challenge, "delivered")
            path = f"/v1/otp/{challenge}/verify"
            for _ in range(5):
                self.assertEqual(client.post(path, headers=A, json={"code": "123000"}).json(), {"verified": False})
            self.assertEqual(client.post(path, headers=A, json={"code": "123456"}).status_code, 409)
            self.assertEqual(client.get(f"/v1/otp/{challenge}", headers=A).json()["state"], "locked")

    def test_whatsapp_otp_verify_and_promo(self):
        outbound = []

        def mock(request):
            outbound.append((request.url.host, json.loads(request.content)))
            if "whatsapp-outbound" in request.url.path:
                return httpx.Response(200, json={"type": "success", "request_id": f"wa-{len(outbound)}"})
            return httpx.Response(200, json={"type": "success", "message": f"sms-{len(outbound)}"})

        with self.fixture.client(mock, **WHATSAPP) as client:
            challenge = client.post("/v1/otp", headers={**A, "Idempotency-Key": "wa-otp-1"},
                                    json={"recipient": INDIA, "provider": "msg91_whatsapp", "purpose": "login"}).json()["id"]
            info = self.fixture.wait(client, "whatsapp", challenge, "provider_accepted")
            self.assertEqual(info["kind"], "otp")
            wa = outbound[-1][1]
            code = wa["payload"]["template"]["to_and_components"][0]["components"]["body_1"]["value"]
            payload = {"requestId": "wa-1", "telNum": INDIA[1:], "event": "delivered"}
            client.post("/v1/msg91/delivery", headers={"X-Connect-MSG91-Secret": HOOK}, json=payload).raise_for_status()
            self.fixture.wait(client, "whatsapp", challenge, "delivered")
            verified = client.post(f"/v1/otp/{challenge}/verify", headers=A, json={"code": code}).json()
            self.assertEqual(verified, {"verified": True, "recipient": INDIA, "purpose": "login", "mode": "live"})
            client.put("/v1/consent", headers=A, json={"recipient": INDIA, "channel": "whatsapp", "evidence": "wa service"}).raise_for_status()
            service = client.post("/v1/messages", headers={**A, "Idempotency-Key": "wa-msg-1"},
                                  json={"channel": "whatsapp", "recipient": INDIA, "provider": "msg91_whatsapp",
                                        "text": "Hello"}).json()["id"]
            self.fixture.wait(client, "whatsapp", service, "provider_accepted")
            client.put("/v1/marketing-consent", headers=A, json={
                "recipient": INDIA, "channel": "whatsapp", "allowed": True, "evidence": "wa promo",
            }).raise_for_status()
            campaign = client.post("/v1/campaigns", headers=A, json={
                "name": "WA promo", "channel": "whatsapp", "provider": "msg91_whatsapp",
                "text": "July offer", "recipients": [INDIA],
            }).json()["id"]
            client.post(f"/v1/campaigns/{campaign}/launch", headers=A).raise_for_status()
            deadline = time.monotonic() + 3
            while len(outbound) < 3 and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertGreaterEqual(len(outbound), 3)

    def test_otp_cloud_message_and_delivery_hook(self):
        outbound = []

        def mock(request):
            self.assertEqual(request.url.path, "/api/v5/flow")
            self.assertEqual(request.headers["authkey"], "test-key")
            outbound.append(json.loads(request.content))
            return httpx.Response(200, json={"type": "success", "message": "msg-ref"})

        with self.fixture.client(mock, **CLOUD) as client:
            challenge = self.issue(client, INDIA, "msg91").json()["id"]
            info = self.fixture.wait(client, "sms", challenge, "provider_accepted")
            result = outbound[0]
            code = result["recipients"][0]["VAR1"]
            self.assertEqual(info["kind"], "otp")
            self.assertEqual(result["template_id"], "otp-template")
            self.assertRegex(code, r"^\d{6}$")
            self.assertEqual(Store(settings(self.db)).get(challenge)["body"], "")
            payload = {"requestId": "msg-ref", "telNum": INDIA[1:], "event": "delivered"}
            self.assertEqual(client.post("/v1/msg91/delivery", json=payload).status_code, 403)
            self.assertEqual(client.post("/v1/msg91/delivery",
                                         headers={"X-Connect-MSG91-Secret": HOOK}, json=payload).status_code, 204)
            self.fixture.wait(client, "sms", challenge, "delivered")
            verified = client.post(f"/v1/otp/{challenge}/verify", headers=A, json={"code": code}).json()
            self.assertEqual(verified, {"verified": True, "recipient": INDIA, "purpose": "checkout", "mode": "live"})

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
        draft = campaign_create(store, "studio", {"name": "Test", "channel": "sms", "provider": "simulator",
                                                  "text": "Demo", "recipients": [INDIA]})
        campaign_launch(store, "studio", draft["id"])
        save_marketing(store, "studio", {**data, "allowed": False})
        self.assertIsNone(store.claim("sms"))
        self.assertEqual(store.history("studio", "sms", 10, 0)[0]["status"], "cancelled")

    def test_cloud_service_and_approved_promo_routes(self):
        sent = []

        def mock(request):
            sent.append(json.loads(request.content))
            return httpx.Response(200, json={"type": "success", "message": f"message-{len(sent)}"})

        with self.fixture.client(mock, **CLOUD) as client:
            client.put("/v1/consent", headers=A, json={
                "recipient": INDIA, "channel": "sms", "evidence": "service consent",
            }).raise_for_status()
            payload = {"recipient": INDIA, "provider": "msg91", "text": "order ABC"}
            headers = {**A, "Idempotency-Key": "service"}
            service = client.post("/v1/messages", headers=headers, json=payload).json()["id"]
            self.fixture.wait(client, "sms", service, "provider_accepted")
            client.put("/v1/marketing-consent", headers=A, json={
                "recipient": INDIA, "channel": "sms", "allowed": True, "evidence": "promo consent reference",
            })
            campaign = client.post("/v1/campaigns", headers=A, json={
                "name": "opt-in", "channel": "sms", "provider": "msg91", "text": "July offer", "recipients": [INDIA],
            }).json()["id"]
            client.post(f"/v1/campaigns/{campaign}/launch", headers=A).raise_for_status()
            deadline = time.monotonic() + 3
            while len(sent) < 2 and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertEqual([message["template_id"] for message in sent], ["service-template", "promo-template"])

    def test_voice_campaign_requires_configured_script_and_returns_escaped_xml(self):
        script = "Your approved offer & reminder"
        config = dict(plivo_id="TEST", plivo_token="token", plivo_from=PHONE,
                      public_url="https://connect.test", voice_promo_script=script, voice_promo_from=INDIA)
        with self.fixture.client(lambda _: httpx.Response(201, json={"request_uuid": "provider-ref"}), **config) as client:
            payload = {"name": "Demo", "channel": "voice", "provider": "plivo", "recipients": [PHONE]}
            self.assertEqual(client.post("/v1/campaigns", headers=A, json={**payload, "text": "unapproved"}).status_code, 422)
            client.put("/v1/marketing-consent", headers=A, json={
                "recipient": PHONE, "channel": "voice", "allowed": True, "evidence": "approved",
            }).raise_for_status()
            campaign = client.post("/v1/campaigns", headers=A, json=payload).json()["id"]
            client.post(f"/v1/campaigns/{campaign}/launch", headers=A).raise_for_status()
            job = client.get("/v1/activity/voice", headers=A).json()[0]["id"]
            self.fixture.wait(client, "voice", job, "provider_accepted")
            query = urlencode({"CallUUID": "call-uuid-123", "RequestUUID": "provider-ref"})
            path = f"/v1/plivo/{job}/answer?{query}"
            signature = hmac.digest(b"token", f"GEThttps://connect.test{path}nonce".encode(), "sha256")
            response = client.get(path, headers={
                "X-Plivo-Signature-V3-Nonce": "nonce",
                "X-Plivo-Signature-V3": base64.b64encode(signature).decode(),
            })
            self.assertEqual(response.status_code, 200)
            self.assertIn("<Speak>Your approved offer &amp; reminder</Speak>", response.text)

    def test_removed_workspace_access_and_stale_call(self):
        with self.fixture.client() as client:
            token = client.post("/v1/api-keys", headers=A, json={"name": "old", "scope": "read"}).json()["token"]
        config = settings(self.db, bootstrap={"other": "other"}, live_workspace="")
        with TestClient(create_app(config)) as client:
            self.assertEqual(client.get("/v1/status", headers={"Authorization": f"Bearer {token}"}).status_code, 401)
        store = Store(settings(self.db))
        store.consent("studio", PHONE, "voice", "test")
        call = store.submit("studio", "voice", {"recipient": PHONE, "provider": "plivo", "ttl": 60}, "old-call")
        store.claim("voice")
        store.transition(call["id"], "provider_accepted", "accepted")
        with store.connection(True) as db:
            db.execute("UPDATE jobs SET updated=? WHERE id=?", (time.time() - 1000, call["id"]))
        store.expire_provider_status()
        self.assertEqual(store.get(call["id"])["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
