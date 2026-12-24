"""WhatsApp messages and one-time codes sent from the paired phone's own WhatsApp account (testing only)."""

import re
import unittest

import test_gateway as suite
from httpphone import handset


class PhoneWhatsAppTests(unittest.TestCase):
    def setUp(self):
        fixture = suite.GatewayTests()
        fixture.setUp()
        self.fixture = fixture
        self.addCleanup(fixture.doCleanups)

    def pair(self, client):
        code = client.post("/v1/handset/pairing-code", headers=suite.A).json()["code"]
        response = client.post("/v1/handset/pair", json={"code": code, "name": "Test Android"})
        self.assertEqual(response.status_code, 200)
        return {"Authorization": "Bearer " + response.json()["token"]}

    def whatsapp(self, client, key, text="hello from the phone", recipient=suite.PHONE):
        return self.fixture.queue(client, "/v1/whatsapp/messages", {
            "recipient": recipient, "text": text, "provider": "handset",
        }, key)

    def test_unpaired_phone_refuses_whatsapp(self):
        with self.fixture.client() as client:
            self.fixture.allow(client, "whatsapp")
            self.assertEqual(self.whatsapp(client, "no-phone").status_code, 409)

    def test_phone_claims_only_the_channels_it_asks_for(self):
        with self.fixture.client() as client:
            auth = self.pair(client)
            self.fixture.allow(client, "whatsapp")
            job = self.whatsapp(client, "wa-1")
            self.assertEqual(job.status_code, 202)
            job_id = job.json()["id"]
            # An SMS-only phone (or one whose WhatsApp automation is off) must leave the WhatsApp job queued.
            self.assertIsNone(client.post("/v1/handset/pull", headers=auth, json={"channels": ["sms"]}).json()["job"])
            pulled = client.post("/v1/handset/pull", headers=auth, json={"channels": ["sms", "whatsapp"]}).json()["job"]
            self.assertEqual(pulled["id"], job_id)
            self.assertEqual(pulled["channel"], "whatsapp")
            self.assertEqual(pulled["body"], "hello from the phone")
            self.assertEqual(pulled["recipient"], suite.PHONE)

    def test_message_without_consent_is_cancelled_before_the_phone_sees_it(self):
        with self.fixture.client() as client:
            auth = self.pair(client)
            job_id = self.whatsapp(client, "no-consent").json()["id"]
            self.assertIsNone(client.post("/v1/handset/pull", headers=auth, json={"channels": ["whatsapp"]}).json()["job"])
            current = self.fixture.wait(client, "whatsapp", job_id, "cancelled")
            self.assertIn("consent", current["events"][-1]["detail"])

    def test_sent_is_accepted_and_delivery_claims_are_refused(self):
        with self.fixture.client() as client:
            auth = self.pair(client)
            self.fixture.allow(client, "whatsapp")
            job_id = self.whatsapp(client, "wa-2").json()["id"]
            client.post("/v1/handset/pull", headers=auth, json={"channels": ["whatsapp"]})
            endpoint = f"/v1/handset/jobs/{job_id}/result"
            # The phone cannot see WhatsApp delivery, so these outcomes are not valid for this channel.
            self.assertEqual(client.post(endpoint, headers=auth, json={"status": "delivered"}).status_code, 422)
            self.assertEqual(client.post(endpoint, headers=auth, json={"status": "ringing"}).status_code, 422)
            self.assertEqual(client.post(endpoint, headers=auth, json={"status": "sent"}).status_code, 204)
            current = self.fixture.wait(client, "whatsapp", job_id, "sent")
            self.assertIn("Send", current["events"][-1]["detail"])

    def test_phone_lists_its_whatsapp_history_masked_and_separate_from_sms(self):
        with self.fixture.client() as client:
            auth = self.pair(client)
            self.fixture.allow(client, "whatsapp")
            job_id = self.whatsapp(client, "wa-hist").json()["id"]
            client.post("/v1/handset/pull", headers=auth, json={"channels": ["whatsapp"]})
            client.post(f"/v1/handset/jobs/{job_id}/result", headers=auth, json={"status": "sent"})

            def ask(channel, **body):
                return client.post("/v1/handset/activity", headers=auth, json={"channel": channel, **body})

            page = ask("whatsapp").json()
            self.assertEqual((page["total"], page["items"][0]["id"], page["items"][0]["status"]), (1, job_id, "sent"))
            self.assertEqual(page["items"][0]["channel"], "whatsapp")
            self.assertNotIn(suite.PHONE, str(page))
            self.assertTrue(all("text" not in item for item in page["items"]))
            self.assertEqual(ask("whatsapp", status="failed").json()["total"], 0)
            self.assertEqual(ask("sms").json()["total"], 0)
            self.assertEqual(client.post("/v1/handset/activity", json={"channel": "whatsapp"}).status_code, 401)

    def test_failure_reason_is_reported_in_plain_words(self):
        with self.fixture.client() as client:
            auth = self.pair(client)
            self.fixture.allow(client, "whatsapp")
            job_id = self.whatsapp(client, "wa-3").json()["id"]
            client.post("/v1/handset/pull", headers=auth, json={"channels": ["whatsapp"]})
            result = client.post(f"/v1/handset/jobs/{job_id}/result", headers=auth,
                                 json={"status": "failed", "reason": "whatsapp_access_off"})
            self.assertEqual(result.status_code, 204)
            current = self.fixture.wait(client, "whatsapp", job_id, "failed")
            self.assertEqual(current["events"][-1]["detail"], handset.FAILURE_REASONS["whatsapp_access_off"])

    def test_unconfirmed_send_is_reported_as_failed_not_sent(self):
        with self.fixture.client() as client:
            auth = self.pair(client)
            self.fixture.allow(client, "whatsapp")
            job_id = self.whatsapp(client, "wa-4").json()["id"]
            client.post("/v1/handset/pull", headers=auth, json={"channels": ["whatsapp"]})
            result = client.post(f"/v1/handset/jobs/{job_id}/result", headers=auth,
                                 json={"status": "failed", "reason": "whatsapp_unconfirmed"})
            self.assertEqual(result.status_code, 204)
            current = self.fixture.wait(client, "whatsapp", job_id, "failed")
            self.assertEqual(current["events"][-1]["detail"], handset.FAILURE_REASONS["whatsapp_unconfirmed"])

    def test_pull_reports_whatsapp_queue_and_phone_health(self):
        with self.fixture.client() as client:
            auth = self.pair(client)
            self.fixture.allow(client, "whatsapp")
            self.whatsapp(client, "wa-health").raise_for_status()
            pull = client.post(
                "/v1/handset/pull",
                headers=auth,
                json={
                    "channels": ["sms"],
                    "whatsapp_installed": True,
                    "whatsapp_access_on": True,
                    "whatsapp_ready": True,
                    "whatsapp_screen_available": False,
                },
            )
            body = pull.raise_for_status().json()
            self.assertTrue(body["whatsapp_jobs_waiting"])
            phones = client.get("/v1/handset", headers=suite.A).json()["phones"]
            phone = next(row for row in phones if row["online"])
            self.assertFalse(phone["whatsapp_ready"])
            self.assertIn("unlock", phone["whatsapp_detail"].lower())

    def test_whatsapp_waits_until_the_phone_requests_the_channel_and_reports_lock_races(self):
        with self.fixture.client() as client:
            auth = self.pair(client)
            self.fixture.allow(client, "whatsapp")
            job_id = self.whatsapp(client, "wa-locked").raise_for_status().json()["id"]
            wait = client.post("/v1/handset/pull", headers=auth, json={"channels": ["sms"]})
            self.assertIsNone(wait.raise_for_status().json()["job"])
            self.assertEqual(self.fixture.wait(client, "whatsapp", job_id, "queued")["status"], "queued")
            claim = client.post("/v1/handset/pull", headers=auth, json={"channels": ["whatsapp"]})
            self.assertEqual(claim.raise_for_status().json()["job"]["id"], job_id)
            client.post(f"/v1/handset/jobs/{job_id}/result", headers=auth,
                        json={"status": "failed", "reason": "whatsapp_screen_locked"}).raise_for_status()
            current = self.fixture.wait(client, "whatsapp", job_id, "failed")
            self.assertEqual(current["events"][-1]["detail"], handset.FAILURE_REASONS["whatsapp_screen_locked"])

    def test_text_limits(self):
        with self.fixture.client() as client:
            self.pair(client)
            self.fixture.allow(client, "whatsapp")
            self.assertEqual(self.whatsapp(client, "too-long", text="x" * 1001).status_code, 422)
            self.assertEqual(self.whatsapp(client, "max-length", text="x" * 1000).status_code, 202)

    def test_removed_cloud_whatsapp_provider_is_rejected(self):
        with self.fixture.client() as client:
            self.fixture.allow(client, "whatsapp")
            response = self.fixture.queue(client, "/v1/whatsapp/messages", {
                "recipient": suite.PHONE, "text": "hi", "provider": "msg91_whatsapp",
            }, "cloud-us")
            self.assertEqual(response.status_code, 422)

    def test_phone_whatsapp_otp_is_sent_once_and_verifies(self):
        with self.fixture.client() as client:
            auth = self.pair(client)
            created = client.post("/v1/otp", headers={**suite.A, "Idempotency-Key": "otp-wa-1"},
                                  json={"recipient": suite.PHONE, "purpose": "login", "provider": "handset_whatsapp"})
            self.assertEqual(created.status_code, 202)
            challenge = created.json()["id"]
            pulled = client.post("/v1/handset/pull", headers=auth, json={"channels": ["whatsapp"]}).json()["job"]
            self.assertEqual(pulled["channel"], "whatsapp")
            match = re.search(r"\b(\d{6})\b", pulled["body"])
            self.assertIsNotNone(match)
            code = match.group(1)
            self.assertEqual(client.post(f"/v1/handset/jobs/{pulled['id']}/result", headers=auth,
                                         json={"status": "sent"}).status_code, 204)
            wrong = "000000" if code != "000000" else "111111"
            self.assertEqual(client.post(f"/v1/otp/{challenge}/verify", headers=suite.A,
                                         json={"code": wrong}).json(), {"verified": False})
            self.assertEqual(client.post(f"/v1/otp/{challenge}/verify", headers=suite.A,
                                         json={"code": code}).json()["verified"], True)
            self.assertEqual(client.post(f"/v1/otp/{challenge}/verify", headers=suite.A,
                                         json={"code": code}).status_code, 409)  # a code works once

    def test_phone_whatsapp_otp_needs_a_paired_phone(self):
        with self.fixture.client() as client:
            created = client.post("/v1/otp", headers={**suite.A, "Idempotency-Key": "otp-wa-unpaired"},
                                  json={"recipient": suite.PHONE, "purpose": "login", "provider": "handset_whatsapp"})
            self.assertEqual(created.status_code, 409)

    def test_another_workspace_cannot_use_this_phone(self):
        with self.fixture.client() as client:
            self.pair(client)
            self.fixture.allow(client, "whatsapp")
            response = self.fixture.queue(client, "/v1/whatsapp/messages", {
                "recipient": suite.PHONE, "text": "hi", "provider": "handset",
            }, "other-workspace", auth=suite.B)
            self.assertEqual(response.status_code, 409)  # that workspace has no paired phone

if __name__ == "__main__":
    unittest.main()
