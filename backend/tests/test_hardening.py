"""Pairing and login throttling, HTTPS enforcement, audit log, encryption at rest, retention and erasure."""

import os
import sqlite3
import time
import unittest

from cryptography.fernet import Fernet

import test_gateway as suite
from httpphone.config import digest
from httpphone.store import Store

NUMBER = "+919876543210"
OTHER_NUMBER = "+919876500001"
PAIR = "/v1/handset/pair"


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

    def rows(self, sql, *args):
        with sqlite3.connect(self.fixture.db) as db:
            return db.execute(sql, args).fetchall()

    def pairing_code(self, client, auth=suite.A):
        return client.post("/v1/handset/pairing-code", headers=auth).json()["code"]

    def pair(self, client, auth=suite.A):
        response = client.post(PAIR, json={"code": self.pairing_code(client, auth), "name": "Test Android"})
        self.assertEqual(response.status_code, 200)
        return bearer(response.json()["token"])


class PairingTests(Base):
    def test_codes_have_eight_digits_and_legacy_six_digit_codes_still_pair(self):
        with self.client() as client:
            code = self.pairing_code(client)
            self.assertRegex(code, r"^\d{8}$")
            self.assertEqual(client.post(PAIR, json={"code": code, "name": "Phone"}).status_code, 200)
            # A six-digit code issued by the previous release is still honoured until it expires.
            with sqlite3.connect(self.fixture.db) as db:
                db.execute("INSERT OR REPLACE INTO handset_pairs (workspace,code_hash,expires) VALUES (?,?,?)",
                           ("studio", digest("123456"), time.time() + 60))
            self.assertEqual(client.post(PAIR, json={"code": "123456", "name": "Phone"}).status_code, 200)
            for bad in ("12345", "123456789", "12ab5678", ""):
                self.assertEqual(client.post(PAIR, json={"code": bad, "name": "Phone"}).status_code, 422)

    def test_an_address_that_keeps_guessing_is_refused_even_with_the_right_code(self):
        with self.client() as client:
            code = self.pairing_code(client)
            wrong = "00000000" if code != "00000000" else "00000001"
            for _ in range(5):
                self.assertEqual(client.post(PAIR, json={"code": wrong, "name": "Phone"}).status_code, 401)
            blocked = client.post(PAIR, json={"code": code, "name": "Phone"})
            self.assertEqual(blocked.status_code, 429)
            self.assertTrue(1 <= int(blocked.headers["Retry-After"]) <= 600)
            # The workspace did not get paired by the refused attempt.
            self.assertFalse(client.get("/v1/handset", headers=suite.A).json()["paired"])

    def test_many_addresses_cannot_split_the_guessing_between_them(self):
        with self.client(trust_proxy=1) as client:
            code = self.pairing_code(client)
            wrong = "00000000" if code != "00000000" else "00000001"
            for index in range(12):
                response = client.post(PAIR, json={"code": wrong, "name": "P"}, headers={"X-Forwarded-For": f"203.0.113.{index}"})
                self.assertEqual(response.status_code, 401)
            fresh = client.post(PAIR, json={"code": code, "name": "P"}, headers={"X-Forwarded-For": "198.51.100.7"})
            self.assertEqual(fresh.status_code, 429)

    def test_forwarding_headers_are_ignored_unless_a_proxy_is_trusted(self):
        with self.client() as client:
            code = self.pairing_code(client)
            wrong = "00000000" if code != "00000000" else "00000001"
            for index in range(5):
                client.post(PAIR, json={"code": wrong, "name": "P"}, headers={"X-Forwarded-For": f"203.0.113.{index}"})
            spoofed = client.post(PAIR, json={"code": code, "name": "P"}, headers={"X-Forwarded-For": "198.51.100.9"})
            self.assertEqual(spoofed.status_code, 429)

    def test_a_successful_pairing_is_not_blocked_by_other_addresses_budget(self):
        with self.client(trust_proxy=1) as client:
            code = self.pairing_code(client)
            for index in range(4):
                client.post(PAIR, json={"code": "00000000", "name": "P"}, headers={"X-Forwarded-For": f"203.0.113.{index}"})
            ok = client.post(PAIR, json={"code": code, "name": "P"}, headers={"X-Forwarded-For": "198.51.100.1"})
            self.assertEqual(ok.status_code, 200)


class LoginThrottleTests(Base):
    def test_repeated_unknown_keys_get_429_but_valid_keys_keep_working(self):
        with self.client() as client:
            for _ in range(9):
                self.assertEqual(client.get("/v1/status", headers=bearer("x" * 40)).status_code, 401)
            blocked = client.get("/v1/status", headers=bearer("y" * 40))
            self.assertEqual(blocked.status_code, 429)
            self.assertIn("Retry-After", blocked.headers)
            self.assertEqual(client.get("/v1/status", headers=suite.A).status_code, 200)
            self.assertEqual(client.get("/v1/status", headers=suite.B).status_code, 200)

    def test_phone_credentials_are_throttled_too(self):
        with self.client() as client:
            statuses = [client.post("/v1/handset/pull", headers=bearer("z" * 43)).status_code for _ in range(11)]
            self.assertEqual(statuses[:9], [401] * 9)
            self.assertEqual(statuses[-1], 429)

    def test_failures_from_different_addresses_are_counted_separately(self):
        with self.client(trust_proxy=1) as client:
            for index in range(15):
                response = client.get("/v1/status", headers={**bearer("x" * 40), "X-Forwarded-For": f"203.0.113.{index}"})
                self.assertEqual(response.status_code, 401)

    def test_bad_webhook_signatures_are_throttled(self):
        with self.client(sms_url="http://test-device", sms_user="test", sms_pass="test", android_webhook_secret="s" * 40) as client:
            codes = [client.post("/v1/android/events", json={}).status_code
                     for _ in range(22)]
            self.assertEqual(codes[0], 403)
            self.assertEqual(codes[-1], 429)


class HttpsTests(Base):
    def test_plain_http_is_refused_when_https_is_required_except_for_health(self):
        with self.client(require_https=True) as client:
            refused = client.get("/v1/status", headers=suite.A)
            self.assertEqual(refused.status_code, 400)
            self.assertIn("HTTPS", refused.json()["detail"])
            self.assertEqual(client.get("/health").status_code, 200)

    def test_a_forwarded_https_header_is_trusted_only_behind_a_proxy(self):
        secure = {**suite.A, "X-Forwarded-Proto": "https"}
        with self.client(require_https=True) as client:
            self.assertEqual(client.get("/v1/status", headers=secure).status_code, 400)
        with self.client(require_https=True, trust_proxy=1) as client:
            response = client.get("/v1/status", headers=secure)
            self.assertEqual(response.status_code, 200)
            self.assertIn("max-age=31536000", response.headers["Strict-Transport-Security"])
            self.assertEqual(client.get("/v1/status", headers=suite.A).status_code, 400)

    def test_hsts_is_only_sent_on_secure_connections(self):
        with self.client() as client:
            self.assertNotIn("Strict-Transport-Security", client.get("/health").headers)
            self.assertIn("Strict-Transport-Security", client.get("https://testserver/health").headers)


class AuditTests(Base):
    def test_sensitive_changes_are_recorded_without_secrets(self):
        with self.client() as client:
            created = client.post("/v1/api-keys", headers=suite.A, json={"name": "Backend", "scope": "dispatch"}).json()
            self.assertTrue(created["token"].startswith("hp_"))
            client.post(f"/v1/api-keys/{created['id']}/rotate", headers=suite.A)
            client.put("/v1/settings", headers=suite.A, json={"sms": True, "voice": False, "limit_per_minute": 9})
            secret = "w" * 40
            client.put("/v1/webhooks", headers=suite.A, json={"url": "https://example.com/hook", "secret": secret})
            client.put("/v1/consent", headers=suite.A, json={"recipient": NUMBER, "channel": "sms", "evidence": "form"})
            client.delete(f"/v1/api-keys/{created['id']}", headers=suite.A)
            self.pair(client)
            entries = client.get("/v1/audit", headers=suite.A).json()
            actions = [entry["action"] for entry in entries]
            for expected in ("key.create", "key.rotate", "key.revoke", "settings.update", "webhook.set",
                             "consent.set", "phone.pairing_code", "phone.paired"):
                self.assertIn(expected, actions)
            self.assertEqual(actions[0], "phone.paired")  # newest first
            dump = str(entries)
            self.assertNotIn(secret, dump)
            self.assertNotIn(created["token"], dump)
            self.assertNotIn(NUMBER, dump)
            self.assertIn("+91", dump)
            self.assertEqual(entries[-1]["actor"], "bootstrap:studio")
            self.assertTrue(all(entry["address"] for entry in entries))

    def test_a_portal_key_is_named_by_its_id_in_the_log(self):
        with self.client() as client:
            admin = client.post("/v1/api-keys", headers=suite.A, json={"name": "Ops", "scope": "admin"}).json()
            client.put("/v1/settings", headers=bearer(admin["token"]), json={"sms": True, "voice": True})
            latest = client.get("/v1/audit", headers=suite.A).json()[0]
            self.assertEqual((latest["action"], latest["actor"]), ("settings.update", f"key:{admin['id']}"))

    def test_log_is_admin_only_and_workspace_scoped(self):
        with self.client() as client:
            reader = client.post("/v1/api-keys", headers=suite.A, json={"name": "R", "scope": "read"}).json()
            self.assertEqual(client.get("/v1/audit", headers=bearer(reader["token"])).status_code, 403)
            client.put("/v1/settings", headers=suite.A, json={"sms": True, "voice": True})
            self.assertEqual(client.get("/v1/audit", headers=suite.B).json(), [])
            self.assertEqual(client.get("/v1/audit?limit=0", headers=suite.A).status_code, 422)


class EncryptionTests(Base):
    def test_api_key_recovery_is_encrypted_scoped_and_audited(self):
        data_key = Fernet.generate_key().decode()
        with self.client(data_key=data_key) as client:
            issued = client.post("/v1/api-keys", headers=suite.A, json={"name": "Reader", "scope": "read"}).json()
            path = f"/v1/api-keys/{issued['id']}"
            self.assertTrue(issued["secret_recoverable"])
            row = self.rows("SELECT token_hash,secret_ciphertext FROM keys WHERE id=?", issued["id"])[0]
            self.assertEqual(row[0], digest(issued["token"]))
            self.assertTrue(row[1].startswith("enc:v1:"))
            self.assertNotIn(issued["token"], row[1])
            listed = client.get("/v1/api-keys", headers=suite.A)
            self.assertTrue(listed.json()[0]["secret_recoverable"])
            self.assertNotIn(issued["token"], listed.text)
            self.assertNotIn(row[1], listed.text)
            self.assertEqual(client.post(path + "/reveal", headers=suite.B).status_code, 404)
            self.assertEqual(client.post(path + "/reveal", headers=bearer(issued["token"])).status_code, 403)

        with self.client(data_key=data_key) as client:
            revealed = client.post(path + "/reveal", headers=suite.A)
            self.assertEqual(revealed.raise_for_status().json(), {"token": issued["token"]})
            self.assertEqual(revealed.headers["Cache-Control"], "no-store")
            audit = client.get("/v1/audit", headers=suite.A)
            self.assertEqual(audit.json()[0]["action"], "key.reveal")
            self.assertNotIn(issued["token"], audit.text)
            client.delete(path, headers=suite.A).raise_for_status()
            self.assertEqual(client.post(path + "/reveal", headers=suite.A).status_code, 404)

    def test_hash_only_keys_keep_working_and_can_be_rotated_into_recoverable_keys(self):
        with self.client() as client:
            issued = client.post("/v1/api-keys", headers=suite.A, json={"name": "Old", "scope": "read"}).json()
            self.assertFalse(issued["secret_recoverable"])
            self.assertIsNone(self.rows("SELECT secret_ciphertext FROM keys WHERE id=?", issued["id"])[0][0])
        path = f"/v1/api-keys/{issued['id']}"
        with self.client(data_key=Fernet.generate_key().decode()) as client:
            self.assertEqual(client.get("/v1/status", headers=bearer(issued["token"])).status_code, 200)
            self.assertEqual(client.post(path + "/reveal", headers=suite.A).status_code, 409)
            rotated = client.post(path + "/rotate", headers=suite.A).raise_for_status().json()
            self.assertEqual(client.get("/v1/status", headers=bearer(issued["token"])).status_code, 401)
            self.assertEqual(client.post(path + "/reveal", headers=suite.A).json(), {"token": rotated["token"]})

    def send_to_phone(self, client, text):
        client.put("/v1/consent", headers=suite.A, json={"recipient": NUMBER, "channel": "sms", "evidence": "form"})
        phone = self.pair(client)
        client.post("/v1/messages", headers={**suite.A, "Idempotency-Key": "enc-1"},
                    json={"recipient": NUMBER, "text": text, "provider": "handset"})
        return phone

    def test_secrets_and_message_text_are_encrypted_on_disk_but_work_normally(self):
        key = Fernet.generate_key().decode()
        text, secret = "Your parcel code is 4821", "w" * 40
        with self.client(data_key=key) as client:
            phone = self.send_to_phone(client, text)
            client.put("/v1/webhooks", headers=suite.A, json={"url": "https://example.com/hook", "secret": secret})
            client.post("/v1/handset/inbound", headers=phone,
                        json={"id": "inbound-0001", "sender": NUMBER, "message": "Reply STOP 9911"})
            stored = [row[0] for row in self.rows("SELECT body FROM jobs")]
            self.assertTrue(stored and all(body.startswith("enc:v1:") for body in stored))
            self.assertTrue(self.rows("SELECT secret FROM workspace_webhooks")[0][0].startswith("enc:v1:"))
            self.assertTrue(self.rows("SELECT message FROM inbound")[0][0].startswith("enc:v1:"))
            self.assertTrue(self.rows("SELECT body FROM webhook_outbox")[0][0].startswith("enc:v1:"))
            raw = b""
            for suffix in ("", "-wal"):
                if os.path.exists(self.fixture.db + suffix):
                    with open(self.fixture.db + suffix, "rb") as handle:
                        raw += handle.read()
            for plain in (text.encode(), secret.encode(), b"Reply STOP 9911"):
                self.assertNotIn(plain, raw)
            pulled = client.post("/v1/handset/pull", headers=phone).json()["job"]
            self.assertEqual(pulled["body"], text)
            self.assertEqual(client.get("/v1/inbox/events", headers=suite.A).json()[0]["message"], "Reply STOP 9911")
            self.assertEqual(client.get("/v1/webhooks", headers=suite.A).json()["url"], "https://example.com/hook")

    def test_migrate_plaintext_history_across_multiple_batches(self):
        store = Store(self.fixture.config)
        store.initialize()
        with store.connection(True) as db:
            for i in range(270):
                payload = {"provider": "handset", "recipient": NUMBER, "text": f"fixture {i}", "ttl": 300}
                store.insert_job(db, "studio", "sms", payload, f"batch-{i}", f"fixture-{i}", time.time())
        from dataclasses import replace
        encrypted = Store(replace(self.fixture.config, data_key=Fernet.generate_key().decode()))
        encrypted.initialize()
        with encrypted.connection() as db:
            rows = db.execute("SELECT body FROM jobs ORDER BY rowid").fetchall()
        self.assertEqual(len(rows), 270)
        self.assertTrue(all(row["body"].startswith("enc:v1:") for row in rows))
        self.assertEqual([encrypted.vault.open(row["body"]) for row in rows], [f"fixture {i}" for i in range(270)])
        encrypted.seal_existing()
        with encrypted.connection() as db:
            self.assertEqual(db.execute("SELECT body FROM jobs ORDER BY rowid").fetchall(), rows)

    def test_adding_a_key_later_encrypts_existing_rows_and_a_wrong_key_is_refused(self):
        text = "Plain text written before encryption"
        with self.client() as client:
            phone = self.send_to_phone(client, text)
            client.put("/v1/webhooks", headers=suite.A, json={"url": "https://example.com/hook", "secret": "w" * 40})
            self.assertEqual(self.rows("SELECT body FROM jobs")[0][0], text)
        key = Fernet.generate_key().decode()
        with self.client(data_key=key) as client:
            self.assertTrue(self.rows("SELECT body FROM jobs")[0][0].startswith("enc:v1:"))
            self.assertTrue(self.rows("SELECT secret FROM workspace_webhooks")[0][0].startswith("enc:v1:"))
            self.assertEqual(client.post("/v1/handset/pull", headers=phone).json()["job"]["body"], text)
        store = Store(suite.settings(self.fixture.db, data_key=Fernet.generate_key().decode()))
        with self.assertRaisesRegex(RuntimeError, "cannot decrypt"):
            store.get(self.rows("SELECT id FROM jobs")[0][0])
        with self.assertRaisesRegex(RuntimeError, "not set"):
            Store(suite.settings(self.fixture.db)).get(self.rows("SELECT id FROM jobs")[0][0])

    def test_a_malformed_key_is_rejected_at_startup(self):
        from httpphone.vault import Vault
        with self.assertRaises(ValueError):
            Vault("not-a-fernet-key")


class ErasureTests(Base):
    def seed(self, client):
        self.pair(client)
        for recipient in (NUMBER, OTHER_NUMBER):
            client.post("/v1/messages", headers={**suite.A, "Idempotency-Key": f"seed{recipient[-4:]}"},
                        json={"recipient": recipient, "text": "Hello"})
            client.put("/v1/consent", headers=suite.A, json={"recipient": recipient, "channel": "sms", "evidence": "form"})
        client.put("/v1/marketing-consent", headers=suite.A, json={
            "recipient": NUMBER, "channel": "sms", "allowed": True, "evidence": "form"})
        client.post("/v1/campaigns", headers=suite.A, json={
            "name": "Spring", "channel": "sms", "text": "Hi", "recipients": [NUMBER, OTHER_NUMBER]})
        with sqlite3.connect(self.fixture.db) as db:
            db.execute("INSERT INTO inbound VALUES ('studio','dev','e1',?,'Reply',  '', ?)", (NUMBER.lstrip("+"), time.time()))
            db.execute("INSERT INTO inbound VALUES ('studio','dev','e2',?,'Other', '', ?)", (OTHER_NUMBER, time.time()))
            db.execute("INSERT INTO inbound VALUES ('other','dev','e3',?,'Elsewhere', '', ?)", (NUMBER, time.time()))

    def test_erasing_a_number_removes_everything_held_about_it(self):
        with self.client() as client:
            self.seed(client)
            result = client.delete(f"/v1/recipients/{NUMBER.replace('+', '%2B')}", headers=suite.A)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()["jobs"], 1)
            self.assertEqual((result.json()["messages"], result.json()["consents"], result.json()["campaigns"]), (1, 2, 1))
            self.assertEqual(self.rows("SELECT count(*) FROM jobs WHERE recipient=?", NUMBER)[0][0], 0)
            self.assertEqual(self.rows("SELECT count(*) FROM events WHERE job_id NOT IN (SELECT id FROM jobs)")[0][0], 0)
            self.assertGreater(self.rows("SELECT count(*) FROM events")[0][0], 0)  # the other number's history stays
            self.assertEqual(self.rows("SELECT count(*) FROM consents WHERE recipient=?", NUMBER)[0][0], 0)
            self.assertEqual(self.rows("SELECT count(*) FROM marketing WHERE recipient=?", NUMBER)[0][0], 0)
            self.assertEqual(self.rows("SELECT count(*) FROM inbound WHERE workspace='studio'")[0][0], 1)
            self.assertEqual(self.rows("SELECT count(*) FROM inbound WHERE workspace='other'")[0][0], 1)
            self.assertNotIn(NUMBER, self.rows("SELECT recipients FROM campaigns")[0][0])
            self.assertIn(OTHER_NUMBER, self.rows("SELECT recipients FROM campaigns")[0][0])
            self.assertEqual(self.rows("SELECT count(*) FROM jobs WHERE recipient=?", OTHER_NUMBER)[0][0], 1)
            entry = client.get("/v1/audit", headers=suite.A).json()[0]
            self.assertEqual(entry["action"], "recipient.erase")
            self.assertNotIn(NUMBER, str(entry))
            # Erasing again is harmless and reports nothing removed.
            again = client.delete(f"/v1/recipients/{NUMBER.lstrip('+')}", headers=suite.A).json()
            self.assertEqual(sum(again.values()), 0)

    def test_erasure_is_admin_only_workspace_scoped_and_validated(self):
        with self.client() as client:
            self.seed(client)
            dispatch = client.post("/v1/api-keys", headers=suite.A, json={"name": "D", "scope": "dispatch"}).json()
            quoted = NUMBER.replace("+", "%2B")
            self.assertEqual(client.delete(f"/v1/recipients/{quoted}", headers=bearer(dispatch["token"])).status_code, 403)
            self.assertEqual(client.delete(f"/v1/recipients/{quoted}").status_code, 401)
            self.assertEqual(client.delete("/v1/recipients/abc", headers=suite.A).status_code, 422)
            # Another workspace erasing the same number leaves this workspace untouched.
            self.assertEqual(sum(client.delete(f"/v1/recipients/{quoted}", headers=suite.B).json().values()), 1)
            self.assertEqual(self.rows("SELECT count(*) FROM jobs WHERE recipient=?", NUMBER)[0][0], 1)

    def test_erasure_also_removes_queued_webhook_payloads_about_the_number(self):
        with self.client() as client:
            client.put("/v1/webhooks", headers=suite.A, json={"url": "https://example.com/hook", "secret": "w" * 40})
            phone = self.pair(client)
            for index, sender in enumerate((NUMBER, OTHER_NUMBER)):
                client.post("/v1/handset/inbound", headers=phone,
                            json={"id": f"inbound-000{index}", "sender": sender, "message": "hi"})
            self.assertEqual(self.rows("SELECT count(*) FROM webhook_outbox")[0][0], 2)
            result = client.delete(f"/v1/recipients/{NUMBER.replace('+', '%2B')}", headers=suite.A).json()
            self.assertEqual(result["queued_webhooks"], 1)
            self.assertEqual(self.rows("SELECT count(*) FROM webhook_outbox")[0][0], 1)


class RetentionTests(Base):
    def age(self, table, column, days):
        with sqlite3.connect(self.fixture.db) as db:
            db.execute(f"UPDATE {table} SET {column}=?", (time.time() - days * 86400,))

    def test_history_and_consent_expire_after_their_configured_periods(self):
        with self.client(retention_days=3, consent_retention_days=10) as client:
            self.pair(client)
            client.post("/v1/messages", headers={**suite.A, "Idempotency-Key": "r1"}, json={"recipient": NUMBER, "text": "hi"})
            client.put("/v1/consent", headers=suite.A, json={"recipient": NUMBER, "channel": "sms", "evidence": "form"})
            client.put("/v1/marketing-consent", headers=suite.A, json={
                "recipient": NUMBER, "channel": "sms", "allowed": True, "evidence": "form"})
            store = client.app.state.store
            store.prune()
            self.assertEqual(self.rows("SELECT count(*) FROM jobs")[0][0], 1)
            self.age("jobs", "created", 4)
            self.age("consents", "updated", 9)
            store.prune()
            self.assertEqual(self.rows("SELECT count(*) FROM jobs")[0][0], 0)
            self.assertEqual(self.rows("SELECT count(*) FROM consents")[0][0], 1)
            self.age("consents", "updated", 11)
            self.age("marketing", "updated", 11)
            store.prune()
            self.assertEqual(self.rows("SELECT count(*) FROM consents")[0][0], 0)
            self.assertEqual(self.rows("SELECT count(*) FROM marketing")[0][0], 0)

    def test_consent_can_be_kept_indefinitely_and_the_audit_log_expires_after_a_year(self):
        with self.client(consent_retention_days=0) as client:
            client.put("/v1/consent", headers=suite.A, json={"recipient": NUMBER, "channel": "sms", "evidence": "form"})
            self.age("consents", "updated", 4000)
            self.age("audit_log", "ts", 400)
            client.app.state.store.prune()
            self.assertEqual(self.rows("SELECT count(*) FROM consents")[0][0], 1)
            self.assertEqual(self.rows("SELECT count(*) FROM audit_log")[0][0], 0)


class CompatibilityTests(Base):
    def test_keys_on_a_database_with_the_device_column_added_later(self):
        with sqlite3.connect(self.fixture.db) as db:
            db.execute("""CREATE TABLE keys (
                token_hash TEXT PRIMARY KEY, id TEXT UNIQUE NOT NULL, workspace TEXT NOT NULL,
                name TEXT NOT NULL, scope TEXT NOT NULL, created REAL NOT NULL)""")
        with self.client() as client:
            self.pair(client)
            device = self.rows("SELECT id FROM handsets")[0][0]
            fixed = client.post("/v1/api-keys", headers=suite.A, json={
                "name": "New bound key", "scope": "dispatch", "device": device,
            }).json()
            stored = client.get("/v1/api-keys", headers=suite.A).json()[0]
            self.assertEqual(stored["id"], fixed["id"])
            self.assertEqual(stored["device"], device)
            self.assertIsInstance(stored["created"], float)
            bound_token, unbound_token = "old-bound-key" * 4, "old-unbound-key" * 4
            with sqlite3.connect(self.fixture.db) as db:
                db.executemany("INSERT INTO keys (token_hash,id,workspace,name,scope,created,device) VALUES (?,?,?,?,?,?,?)", [
                    (digest(bound_token), "old-bound", "studio", "Old bound", "dispatch", device, 1750000000.25),
                    (digest(unbound_token), "old-unbound", "studio", "Old unbound", "read", "", 1750000001.25),
                ])

        for _ in range(2):
            with self.client() as client:
                keys = {item["id"]: item for item in client.get("/v1/api-keys", headers=suite.A).json()}
                self.assertEqual((keys["old-bound"]["device"], keys["old-bound"]["created"]), (device, 1750000000.25))
                self.assertEqual((keys["old-unbound"]["device"], keys["old-unbound"]["created"]), ("", 1750000001.25))
                self.assertEqual(keys[fixed["id"]], stored)
                self.assertEqual(client.get("/v1/status", headers=bearer(bound_token)).json()["key_device"], device)
                self.assertEqual(client.get("/v1/status", headers=bearer(unbound_token)).status_code, 200)

    def test_keys_issued_before_the_rename_still_authenticate(self):
        with self.client() as client:
            legacy = "a4c_" + "L" * 43
            with sqlite3.connect(self.fixture.db) as db:
                db.execute("INSERT INTO keys (token_hash,id,workspace,name,scope,created) VALUES (?,?,?,?,?,?)",
                           (digest(legacy), "legacyid", "studio", "Old", "read", time.time()))
            self.assertEqual(client.get("/v1/status", headers=bearer(legacy)).json()["scope"], "read")

    def test_database_default_follows_the_new_name_but_keeps_an_existing_legacy_file(self):
        import os
        import tempfile
        from httpphone.config import database_path
        with tempfile.TemporaryDirectory() as folder:
            before = os.getcwd()
            os.chdir(folder)
            try:
                os.mkdir("data")
                self.assertEqual(database_path(""), "data/httpphone.sqlite3")
                open("data/connect.sqlite3", "w").close()
                self.assertEqual(database_path(""), "data/connect.sqlite3")
                open("data/httpphone.sqlite3", "w").close()
                self.assertEqual(database_path(""), "data/httpphone.sqlite3")
                self.assertEqual(database_path("custom.db"), "custom.db")
            finally:
                os.chdir(before)


class ThrottleUnitTests(unittest.TestCase):
    def test_window_slides_and_is_bounded(self):
        from httpphone.throttle import Window
        window = Window(3, 60)
        for second in range(3):
            window.fail("a", now=second)
        self.assertEqual(window.retry_after("a", now=3), 57)
        self.assertEqual(window.retry_after("b", now=3), 0)
        self.assertEqual(window.retry_after("a", now=61), 0)
        for _ in range(50):
            window.fail("c", now=100)
        self.assertEqual(len(window.hits["c"]), 3)


if __name__ == "__main__":
    unittest.main()


class PortalPolicy(Base):
    def test_portal_allows_data_images_for_the_pairing_qr(self):
        with self.client() as client:
            policy = client.get("/").headers["Content-Security-Policy"]
            directives = {part.split()[0]: part.split()[1:] for part in policy.split(";") if part.strip()}
            # The pairing QR is a data: URL; without img-src it falls back to default-src 'self' and is blocked.
            self.assertIn("data:", directives["img-src"])
            self.assertNotIn("'unsafe-inline'", directives.get("script-src", []))
