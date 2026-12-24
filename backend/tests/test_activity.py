"""Message text in the portal, failure reporting from the phone, and the phone's own activity list."""

import sqlite3
import time
import unittest

from cryptography.fernet import Fernet

import test_gateway as suite

NUMBER = "+919876543210"
OTHER = "+919876500001"


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


class Base(unittest.TestCase):
    def setUp(self):
        fixture = suite.GatewayTests()
        fixture.setUp()
        self.fixture = fixture
        self.addCleanup(fixture.doCleanups)

    def client(self, **overrides):
        return self.fixture.client(**overrides)

    def pair(self, client, auth=suite.A):
        code = client.post("/v1/handset/pairing-code", headers=auth).json()["code"]
        return bearer(client.post("/v1/handset/pair", json={"code": code, "name": "Phone"}).json()["token"])

    def consent(self, client, number=NUMBER, auth=suite.A):
        client.put("/v1/consent", headers=auth, json={"recipient": number, "channel": "sms", "evidence": "form"})
        client.put("/v1/consent", headers=auth, json={"recipient": number, "channel": "voice", "evidence": "form"})

    def send(self, client, key, text="Hello from HTTPPhone", number=NUMBER, auth=suite.A, channel="messages", device=None):
        body = {"recipient": number, "provider": "handset"}
        if device:
            body["device"] = device
        body.update({"text": text} if channel == "messages" else {})
        return client.post(f"/v1/{channel}", headers={**auth, "Idempotency-Key": key}, json=body)

    def rows(self, sql, *args):
        with sqlite3.connect(self.fixture.db) as db:
            return db.execute(sql, args).fetchall()


class MessageTextTests(Base):
    def test_portal_history_and_detail_show_the_full_message_text(self):
        text = "Your order #4821 has shipped. " + "Track it at https://example.com/t/4821. " * 8
        text = text.strip()
        with self.client() as client:
            self.consent(client)
            phone = self.pair(client)
            job = self.send(client, "t1", text).json()
            pulled = client.post("/v1/handset/pull", headers=phone).json()["job"]
            self.assertEqual(pulled["body"], text)
            client.post(f"/v1/handset/jobs/{job['id']}/result", headers=phone, json={"status": "sent"})
            client.post(f"/v1/handset/jobs/{job['id']}/result", headers=phone, json={"status": "delivered"})
            listed = client.get("/v1/activity/sms", headers=suite.A).json()[0]
            self.assertEqual((listed["status"], listed["text"]), ("delivered", text))
            self.assertEqual(client.get(f"/v1/activity/sms/{job['id']}", headers=suite.A).json()["text"], text)

    def test_live_history_filters_before_counting_and_paginating(self):
        with self.client(sms_url="http://android.test", sms_user="u", sms_pass="p") as client:
            self.consent(client)
            self.pair(client)
            live = self.send(client, "live-filter").raise_for_status().json()
            client.post("/v1/messages", headers={**suite.A, "Idempotency-Key": "android-filter"}, json={
                "recipient": NUMBER, "text": "Android route", "provider": "android",
            }).raise_for_status()
            response = client.get("/v1/activity/sms", headers=suite.A, params={"provider": "handset", "limit": 1})
            self.assertEqual(response.raise_for_status().headers["X-Total-Count"], "1")
            self.assertEqual([item["id"] for item in response.json()], [live["id"]])
            response = client.get("/v1/activity/sms", headers=suite.A,
                                  params={"provider": "handset", "limit": 1, "offset": 1})
            self.assertEqual(response.raise_for_status().json(), [])

    def test_unified_activity_does_not_500_when_message_body_cannot_be_decrypted(self):
        key = Fernet.generate_key().decode()
        with self.client(data_key=key) as client:
            self.consent(client)
            self.pair(client)
            self.send(client, "enc-body", "classified").raise_for_status()
        with self.client(data_key=Fernet.generate_key().decode()) as client:
            response = client.get("/api/v1/activity", headers=suite.A)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["items"][0]["text"], "")

    def test_text_is_workspace_scoped_and_hidden_from_other_tenants(self):
        with self.client() as client:
            self.consent(client)
            self.pair(client)
            job = self.send(client, "t2", "private text").json()
            self.assertEqual(client.get(f"/v1/activity/sms/{job['id']}", headers=suite.B).status_code, 404)
            self.assertEqual(client.get("/v1/activity/sms", headers=suite.B).json(), [])

    def test_text_can_be_cleared_when_a_job_finishes(self):
        with self.client(message_text_days=0) as client:
            self.consent(client)
            phone = self.pair(client)
            job = self.send(client, "t3", "short lived").json()
            client.post("/v1/handset/pull", headers=phone)
            client.post(f"/v1/handset/jobs/{job['id']}/result", headers=phone, json={"status": "sent"})
            self.assertEqual(client.get(f"/v1/activity/sms/{job['id']}", headers=suite.A).json()["text"], "short lived")
            client.post(f"/v1/handset/jobs/{job['id']}/result", headers=phone, json={"status": "delivered"})
            self.assertEqual(client.get(f"/v1/activity/sms/{job['id']}", headers=suite.A).json()["text"], "")

    def test_text_expires_after_the_configured_days_but_the_log_row_stays(self):
        with self.client(message_text_days=2, retention_days=30) as client:
            self.consent(client)
            phone = self.pair(client)
            job = self.send(client, "t4", "kept two days").json()
            client.post("/v1/handset/pull", headers=phone)
            client.post(f"/v1/handset/jobs/{job['id']}/result", headers=phone, json={"status": "delivered"})
            client.app.state.store.prune()
            self.assertEqual(client.get(f"/v1/activity/sms/{job['id']}", headers=suite.A).json()["text"], "kept two days")
            with sqlite3.connect(self.fixture.db) as db:
                db.execute("UPDATE jobs SET created=?", (time.time() - 3 * 86400,))
            client.app.state.store.prune()
            row = client.get(f"/v1/activity/sms/{job['id']}", headers=suite.A).json()
            self.assertEqual((row["text"], row["status"]), ("", "delivered"))

    def test_text_is_encrypted_on_disk_when_a_data_key_is_set(self):
        from cryptography.fernet import Fernet
        with self.client(data_key=Fernet.generate_key().decode()) as client:
            self.consent(client)
            phone = self.pair(client)
            job = self.send(client, "t5", "secret words 99").json()
            client.post("/v1/handset/pull", headers=phone)
            client.post(f"/v1/handset/jobs/{job['id']}/result", headers=phone, json={"status": "delivered"})
            self.assertTrue(self.rows("SELECT body FROM jobs")[0][0].startswith("enc:v1:"))
            self.assertEqual(client.get(f"/v1/activity/sms/{job['id']}", headers=suite.A).json()["text"], "secret words 99")


class FailureReportingTests(Base):
    def test_every_reason_the_app_can_send_is_accepted_and_explained_in_the_portal(self):
        reasons = {
            "sms_limit": "sending limit", "radio_off": "radio is off", "no_service": "no mobile service",
            "invalid_message": "rejected", "generic_failure": "failure", "permission": "permission",
            "sim_unavailable": "SIM", "delivery_failed": "carrier", "message_too_long": "too long",
        }
        with self.client(max_per_minute=60) as client:
            self.consent(client)
            phone = self.pair(client)
            for index, (reason, words) in enumerate(reasons.items()):
                job = self.send(client, f"f{index}").json()
                client.post("/v1/handset/pull", headers=phone)
                done = client.post(f"/v1/handset/jobs/{job['id']}/result", headers=phone,
                                   json={"status": "failed", "reason": reason})
                self.assertEqual(done.status_code, 204, reason)
                detail = client.get(f"/v1/activity/sms/{job['id']}", headers=suite.A).json()
                self.assertEqual(detail["status"], "failed")
                self.assertIn(words.lower(), detail["events"][-1]["detail"].lower(), reason)

    def test_unknown_reasons_are_rejected_not_stored(self):
        with self.client() as client:
            self.consent(client)
            phone = self.pair(client)
            job = self.send(client, "bad").json()
            client.post("/v1/handset/pull", headers=phone)
            response = client.post(f"/v1/handset/jobs/{job['id']}/result", headers=phone,
                                   json={"status": "failed", "reason": "<script>"})
            self.assertEqual(response.status_code, 422)

    def test_a_late_or_repeated_report_is_answered_without_breaking_the_phone(self):
        with self.client() as client:
            self.consent(client)
            phone = self.pair(client)
            job = self.send(client, "late").json()
            client.post("/v1/handset/pull", headers=phone)
            report = lambda status: client.post(f"/v1/handset/jobs/{job['id']}/result", headers=phone, json={"status": status})
            self.assertEqual(report("sent").status_code, 204)
            self.assertEqual(report("sent").status_code, 204)  # repeated
            self.assertEqual(report("delivered").status_code, 204)
            self.assertEqual(report("sent").status_code, 409)  # late: the portal keeps "delivered"
            self.assertEqual(client.get(f"/v1/activity/sms/{job['id']}", headers=suite.A).json()["status"], "delivered")

    def test_a_call_the_phone_never_finished_does_not_stay_ringing_forever(self):
        from httpphone.handset import sweep
        with self.client() as client:
            self.consent(client)
            phone = self.pair(client)
            job = self.send(client, "call1", channel="calls").json()
            client.post("/v1/handset/pull", headers=phone)
            client.post(f"/v1/handset/jobs/{job['id']}/result", headers=phone, json={"status": "ringing"})
            sweep(client.app.state.store)
            self.assertEqual(client.get(f"/v1/activity/voice/{job['id']}", headers=suite.A).json()["status"], "ringing")
            with sqlite3.connect(self.fixture.db) as db:
                db.execute("UPDATE jobs SET updated=?", (time.time() - 7300,))
            sweep(client.app.state.store)
            detail = client.get(f"/v1/activity/voice/{job['id']}", headers=suite.A).json()
            self.assertEqual(detail["status"], "unknown")
            self.assertIn("never reported", detail["events"][-1]["detail"])


class PhoneActivityTests(Base):
    def ask(self, client, phone, **body):
        return client.post("/v1/handset/activity", headers=phone, json={"channel": "sms", **body})

    def test_phone_lists_its_jobs_with_portal_statuses_masked_and_without_text(self):
        with self.client(max_per_minute=60) as client:
            self.consent(client)
            self.consent(client, OTHER)
            phone = self.pair(client)
            delivered = self.send(client, "a1", "one").json()
            client.post("/v1/handset/pull", headers=phone)
            client.post(f"/v1/handset/jobs/{delivered['id']}/result", headers=phone, json={"status": "delivered"})
            failed = self.send(client, "a2", "two", OTHER).json()
            client.post("/v1/handset/pull", headers=phone)
            client.post(f"/v1/handset/jobs/{failed['id']}/result", headers=phone,
                        json={"status": "failed", "reason": "no_service"})
            device, = client.get("/v1/handset", headers=suite.A).json()["phones"]
            queued = self.send(client, "a3", "three", device=device["id"]).raise_for_status().json()
            cancelled = self.send(client, "a4", "four", device=device["id"]).raise_for_status().json()
            client.post(f"/v1/activity/sms/{cancelled['id']}/cancel", headers=suite.A)

            everything = self.ask(client, phone).json()
            self.assertEqual(everything["total"], 4)
            statuses = {item["id"]: item["status"] for item in everything["items"]}
            self.assertEqual(statuses, {delivered["id"]: "delivered", failed["id"]: "failed",
                                        queued["id"]: "queued", cancelled["id"]: "cancelled"})
            self.assertNotIn(NUMBER, str(everything))
            self.assertTrue(all("text" not in item for item in everything["items"]))
            self.assertIn("mobile service", next(i for i in everything["items"] if i["id"] == failed["id"])["detail"])
            only = self.ask(client, phone, status="failed").json()
            self.assertEqual([item["id"] for item in only["items"]], [failed["id"]])
            self.assertEqual(self.ask(client, phone, status="expired").json()["total"], 0)
            page = self.ask(client, phone, limit=2, offset=0).json()
            self.assertEqual((len(page["items"]), page["hasMore"]), (2, True))
            self.assertFalse(self.ask(client, phone, limit=2, offset=2).json()["hasMore"])
            self.assertEqual(self.ask(client, phone, recipient="500001").json()["total"], 1)

    def test_phone_activity_is_authenticated_validated_and_scoped(self):
        with self.client() as client:
            self.consent(client)
            self.consent(client, auth=suite.B)
            phone = self.pair(client)
            other = self.pair(client, suite.B)
            first, = client.get("/v1/handset", headers=suite.A).json()["phones"]
            second, = client.get("/v1/handset", headers=suite.B).json()["phones"]
            job1 = self.send(client, "s1", device=first["id"]).raise_for_status().json()["id"]
            job2 = self.send(client, "s2", auth=suite.B, device=second["id"]).raise_for_status().json()["id"]
            self.assertEqual(client.post("/v1/handset/activity", json={"channel": "sms"}).status_code, 401)
            self.assertEqual(client.post("/v1/handset/activity", headers=suite.A, json={"channel": "sms"}).status_code, 401)
            self.assertEqual(self.ask(client, phone, status="nope").status_code, 422)
            for bad in ({"limit": 0}, {"limit": 51}, {"offset": -1}, {"recipient": "abc"}, {"since": -1}):
                self.assertEqual(self.ask(client, phone, **bad).status_code, 422, bad)
            self.assertEqual(client.post("/v1/handset/activity", headers=phone, json={"channel": "email"}).status_code, 422)
            for handset_token, job in ((phone, job1), (other, job2)):
                history = self.ask(client, handset_token).raise_for_status().json()
                self.assertEqual(history["total"], 1)
                self.assertEqual([item["id"] for item in history["items"]], [job])

    def test_phone_does_not_see_jobs_that_use_other_routes(self):
        with self.client() as client:
            phone = self.pair(client)
            client.post("/v1/calls", headers={**suite.A, "Idempotency-Key": "web-only"},
                        json={"recipient": NUMBER, "provider": "web"}).raise_for_status()
            self.assertEqual(self.ask(client, phone).json()["total"], 0)


if __name__ == "__main__":
    unittest.main()
