"""Portal sign-in: first-run setup, passwords, sessions, CSRF, persistence across restarts, recovery and passkeys."""

import base64
import hashlib
import json
import os
import sqlite3
import stat
import time
import unittest
from unittest import mock

import cbor2
from argon2 import PasswordHasher
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

import test_gateway as suite
from httpphone import accounts, admin
from httpphone.main import create_app

PASSWORD = "correct horse battery staple"
OTHER_PASSWORD = "a different long passphrase 42"
CHEAP = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Base(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(accounts, "HASHER", CHEAP)
        patch.start()
        self.addCleanup(patch.stop)
        fixture = suite.GatewayTests()
        fixture.setUp()
        self.fixture = fixture

    def fresh(self, **overrides):
        """A brand new server: no configured administrator key, nothing in the database."""
        options = {"bootstrap": {}, "live_workspace": "", **overrides}
        return self.fixture.client(**options)

    def setup_account(self, client, username="owner", password=PASSWORD, **extra):
        code = accounts.read_setup_code(client.app.state.store)
        return client.post("/v1/auth/setup", json={"username": username, "password": password, "setup_code": code, **extra})

    def csrf(self, client):
        return {"X-CSRF-Token": client.get("/v1/auth/state").json()["session"]["csrf"]}


class PasswordMemoryTests(Base):
    def test_dummy_keeps_default_argon2_parameters(self):
        self.assertFalse(PasswordHasher().check_needs_rehash(accounts._DUMMY))

    def test_busy_password_slot_does_not_throttle_a_valid_account_or_block_health(self):
        with self.fresh() as client:
            self.assertEqual(self.setup_account(client).status_code, 200)
            data = {"username": "owner", "password": PASSWORD}
            with accounts._password_slot():
                for _ in range(6):
                    busy = client.post("/v1/auth/login", json=data)
                    self.assertEqual(busy.status_code, 503)
                    self.assertEqual(busy.headers["Retry-After"], "1")
                self.assertEqual(client.get("/health").status_code, 200)
            self.assertEqual(client.post("/v1/auth/login", json=data).status_code, 200)


class SetupTests(Base):
    def test_a_new_server_asks_for_setup_and_keeps_the_code_private(self):
        with self.fresh() as client:
            state = client.get("/v1/auth/state").json()
            self.assertEqual((state["setup_required"], state["session"], state["passkeys"]), (True, None, False))
            path = accounts.setup_code_path(client.app.state.store)
            self.assertTrue(path.exists())
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertNotIn(path.read_text().strip(), client.get("/v1/auth/state").text)

    def test_setup_needs_the_code_then_signs_in_and_removes_it(self):
        with self.fresh() as client:
            wrong = client.post("/v1/auth/setup", json={"username": "owner", "password": PASSWORD, "setup_code": "0000-0000"})
            self.assertEqual(wrong.status_code, 401)
            self.assertEqual(client.get("/v1/auth/state").json()["setup_required"], True)
            made = self.setup_account(client)
            self.assertEqual(made.status_code, 200, made.text)
            body = made.json()
            self.assertEqual((body["username"], body["workspace"], body["method"]), ("owner", "main", "password"))
            cookie = made.headers["set-cookie"].lower()
            self.assertIn("httponly", cookie)
            self.assertIn("samesite=strict", cookie)
            self.assertFalse(accounts.setup_code_path(client.app.state.store).exists())
            self.assertEqual(client.get("/v1/auth/state").json()["setup_required"], False)
            again = client.post("/v1/auth/setup", json={"username": "x" * 5, "password": PASSWORD, "setup_code": "anything"})
            self.assertEqual(again.status_code, 409)

    def test_guessing_the_setup_code_is_blocked_even_for_the_right_code(self):
        with self.fresh() as client:
            for guess in range(12):
                client.post("/v1/auth/setup", json={"username": "owner", "password": PASSWORD, "setup_code": f"bad-{guess}"})
            blocked = self.setup_account(client)
            self.assertEqual(blocked.status_code, 429)
            self.assertIn("Retry-After", blocked.headers)
            self.assertEqual(client.get("/v1/auth/state").json()["setup_required"], True)

    def test_weak_passwords_and_names_are_refused_with_a_reason(self):
        with self.fresh() as client:
            for password, words in (("short", "at least 12"), ("password1234", "too common"), ("owner-owner-owner", "username"),
                                    ("aaaaaaaaaaaaaaaa", "repeats")):
                response = self.setup_account(client, password=password)
                self.assertEqual(response.status_code, 422, password)
                self.assertIn(words, response.json()["detail"])
            self.assertEqual(self.setup_account(client, username="A!").status_code, 422)
            self.assertEqual(client.get("/v1/auth/state").json()["setup_required"], True)

    def test_a_server_with_no_admin_key_can_run_a_workspace_from_the_account_alone(self):
        with self.fresh(live_workspace="main") as client:
            self.assertEqual(self.setup_account(client).status_code, 200)
            self.assertEqual(client.get("/v1/status").json()["workspace"], "main")
            code = client.post("/v1/handset/pairing-code", headers=self.csrf(client)).json()["code"]
            token = client.post("/v1/handset/pair", json={"code": code, "name": "Phone"}).json()["token"]
            phone = {"Authorization": f"Bearer {token}"}
            client.put("/v1/consent", headers=self.csrf(client),
                       json={"recipient": suite.PHONE, "channel": "sms", "evidence": "form"})
            sent = client.post("/v1/messages", headers={**self.csrf(client), "Idempotency-Key": "k1"},
                               json={"recipient": suite.PHONE, "text": "hello", "provider": "handset"})
            self.assertEqual(sent.status_code, 202, sent.text)
            self.assertEqual(client.post("/v1/handset/pull", headers=phone).json()["job"]["id"], sent.json()["id"])


class PasswordLoginTests(Base):
    def test_unknown_user_and_wrong_password_look_the_same(self):
        with self.fresh() as client:
            self.setup_account(client)
            client.post("/v1/auth/logout", headers=self.csrf(client))
            client.cookies.clear()
            unknown = client.post("/v1/auth/login", json={"username": "nobody", "password": PASSWORD})
            wrong = client.post("/v1/auth/login", json={"username": "owner", "password": "wrong password here"})
            self.assertEqual((unknown.status_code, wrong.status_code), (401, 401))
            self.assertEqual(unknown.json(), wrong.json())

    def test_repeated_failures_lock_the_account_even_for_the_right_password_but_not_others(self):
        with self.fresh() as client:
            self.setup_account(client)
            accounts.create_account(client.app.state.store, "second", "second", OTHER_PASSWORD, one_per_workspace=False)
            client.cookies.clear()
            for _ in range(10):
                client.post("/v1/auth/login", json={"username": "owner", "password": "guessing 12345 words"})
            locked = client.post("/v1/auth/login", json={"username": "owner", "password": PASSWORD})
            self.assertEqual(locked.status_code, 429)
            self.assertIn("Retry-After", locked.headers)
        with self.fresh(trust_proxy=1) as client:  # a different address is not locked out of the other account
            ok = client.post("/v1/auth/login", json={"username": "second", "password": OTHER_PASSWORD},
                             headers={"X-Forwarded-For": "203.0.113.9"})
            self.assertEqual(ok.status_code, 200, ok.text)

    def test_cookie_session_reads_data_and_the_api_key_still_works(self):
        with self.fixture.client() as client:  # configured admin key AND an account for the same workspace
            self.setup_account(client)
            self.assertEqual(client.get("/v1/status").json()["workspace"], "studio")
            self.assertEqual(client.get("/v1/status", headers=suite.A).json()["workspace"], "studio")
            self.assertEqual(client.get("/v1/status", headers=suite.B).json()["workspace"], "other")

    def test_a_session_only_ever_sees_its_own_workspace(self):
        with self.fixture.client() as client:
            self.setup_account(client)
            code_a = client.post("/v1/handset/pairing-code", headers=self.csrf(client)).json()["code"]
            client.post("/v1/handset/pair", json={"code": code_a, "name": "Studio Phone"})
            code_b = client.post("/v1/handset/pairing-code", headers=suite.B).json()["code"]
            client.post("/v1/handset/pair", json={"code": code_b, "name": "Other Phone"})
            client.post("/v1/messages", headers={**self.csrf(client), "Idempotency-Key": "o1"}, json={"recipient": suite.PHONE, "text": "mine"})
            client.post("/v1/messages", headers={**suite.B, "Idempotency-Key": "o2"}, json={"recipient": suite.PHONE, "text": "theirs"})
            texts = [row["text"] for row in client.get("/v1/activity/sms").json()]
            self.assertEqual(texts, ["mine"])
            self.assertEqual(client.get("/v1/auth/account").json()["workspace"], "studio")

    def test_changes_through_a_cookie_need_the_csrf_token_and_a_same_origin_request(self):
        with self.fresh() as client:
            self.setup_account(client)
            body = {"sms": True, "voice": False}
            self.assertEqual(client.put("/v1/settings", json=body).status_code, 403)
            self.assertEqual(client.put("/v1/settings", json=body, headers={"X-CSRF-Token": "guess"}).status_code, 403)
            token = self.csrf(client)
            self.assertEqual(client.put("/v1/settings", json=body, headers={**token, "Origin": "https://evil.example"}).status_code, 403)
            self.assertEqual(client.put("/v1/settings", json=body, headers={**token, "Origin": "http://testserver"}).status_code, 200)
            self.assertEqual(client.get("/v1/status").status_code, 200)  # reading needs no token

    def test_logout_revokes_the_session_for_good(self):
        with self.fresh() as client:
            self.setup_account(client)
            stolen = client.cookies.get("hp_session")
            self.assertEqual(client.post("/v1/auth/logout", headers=self.csrf(client)).status_code, 204)
            client.cookies.clear()
            client.cookies.set("hp_session", stolen)
            self.assertEqual(client.get("/v1/status").status_code, 401)
            self.assertIsNone(client.get("/v1/auth/state").json()["session"])

    def test_sessions_expire_when_idle_or_too_old(self):
        with self.fresh() as client:
            self.setup_account(client)
            with sqlite3.connect(self.fixture.db) as db:
                db.execute("UPDATE sessions SET last_seen=?", (time.time() - accounts.SESSION_IDLE_SECONDS - 5,))
            self.assertEqual(client.get("/v1/status").status_code, 401)
            self.assertEqual(sqlite3.connect(self.fixture.db).execute("SELECT count(*) FROM sessions").fetchone()[0], 0)
            client.post("/v1/auth/login", json={"username": "owner", "password": PASSWORD})
            with sqlite3.connect(self.fixture.db) as db:
                db.execute("UPDATE sessions SET expires=?", (time.time() - 1,))
            self.assertEqual(client.get("/v1/status").status_code, 401)

    def test_every_sign_in_gets_a_new_session_id(self):
        with self.fresh() as client:
            self.setup_account(client)
            first = client.cookies.get("hp_session")
            client.post("/v1/auth/login", json={"username": "owner", "password": PASSWORD})
            self.assertNotEqual(first, client.cookies.get("hp_session"))

    def test_over_https_the_cookie_is_host_bound_and_secure(self):
        with TestClient(create_app(self.fixture.config.__class__(**{**self.fixture.config.__dict__, "bootstrap": {}, "live_workspace": ""})),
                        base_url="https://testserver") as client:
            made = self.setup_account(client)
            cookie = made.headers["set-cookie"]
            self.assertTrue(cookie.startswith("__Host-hp_session="), cookie)
            self.assertIn("Secure", cookie)
            self.assertIn("HttpOnly", cookie)
            self.assertEqual(client.get("/v1/status").status_code, 200)

    def test_password_change_needs_the_current_password_and_signs_other_browsers_out(self):
        with self.fresh() as client:
            self.setup_account(client)
            laptop = client.cookies.get("hp_session")
            phone = TestClient(client.app, base_url="http://testserver")
            phone.post("/v1/auth/login", json={"username": "owner", "password": PASSWORD})
            self.assertEqual(phone.get("/v1/status").status_code, 200)
            headers = self.csrf(client)
            wrong = client.put("/v1/auth/password", headers=headers,
                               json={"current_password": "not the password", "new_password": OTHER_PASSWORD})
            self.assertEqual(wrong.status_code, 403)
            weak = client.put("/v1/auth/password", headers=headers, json={"current_password": PASSWORD, "new_password": "short"})
            self.assertEqual(weak.status_code, 422)
            changed = client.put("/v1/auth/password", headers=headers,
                                 json={"current_password": PASSWORD, "new_password": OTHER_PASSWORD})
            self.assertEqual(changed.status_code, 204)
            self.assertEqual(client.cookies.get("hp_session"), laptop)
            self.assertEqual(client.get("/v1/status").status_code, 200)   # the browser that changed it stays in
            self.assertEqual(phone.get("/v1/status").status_code, 401)    # the other one is out
            client.cookies.clear()
            self.assertEqual(client.post("/v1/auth/login", json={"username": "owner", "password": PASSWORD}).status_code, 401)
            self.assertEqual(client.post("/v1/auth/login", json={"username": "owner", "password": OTHER_PASSWORD}).status_code, 200)

    def test_an_access_key_session_can_create_the_workspace_account_once(self):
        with self.fixture.client() as client:
            setup_code = accounts.setup_code_path(client.app.state.store)
            self.assertTrue(setup_code.is_file())
            made = client.post("/v1/auth/account", headers=suite.A, json={"username": "studio-owner", "password": PASSWORD})
            self.assertEqual(made.status_code, 201, made.text)
            self.assertFalse(setup_code.exists())
            self.assertEqual(client.post("/v1/auth/account", headers=suite.A,
                                         json={"username": "second", "password": PASSWORD}).status_code, 409)
            client.cookies.clear()
            self.assertEqual(client.post("/v1/auth/login", json={"username": "studio-owner", "password": PASSWORD}).status_code, 200)
            self.assertEqual(client.post("/v1/auth/account", json={"username": "nokey", "password": PASSWORD}).status_code, 403)
            scoped = client.post("/v1/api-keys", headers=suite.A, json={"name": "reader", "scope": "read"}).json()["token"]
            denied = client.post("/v1/auth/account", headers={"Authorization": f"Bearer {scoped}"},
                                 json={"username": "reader", "password": PASSWORD})
            self.assertEqual(denied.status_code, 403)

    def test_account_actions_are_audited_without_secrets(self):
        with self.fresh(live_workspace="main") as client:
            self.setup_account(client)
            client.put("/v1/auth/password", headers=self.csrf(client),
                       json={"current_password": PASSWORD, "new_password": OTHER_PASSWORD})
            rows = client.get("/v1/audit").json()
            actions = [row["action"] for row in rows]
            self.assertIn("account.create", actions)
            self.assertIn("auth.login", actions)
            self.assertIn("account.password", actions)
            self.assertNotIn(PASSWORD, json.dumps(rows))
            self.assertNotIn(OTHER_PASSWORD, json.dumps(rows))


class PersistenceAndRecoveryTests(Base):
    def test_accounts_sessions_and_data_survive_a_restart(self):
        with self.fixture.client() as first:
            self.setup_account(first)
            code = first.post("/v1/handset/pairing-code", headers=self.csrf(first)).json()["code"]
            first.post("/v1/handset/pair", json={"code": code, "name": "Phone"})
            session = first.cookies.get("hp_session")
            first.post("/v1/messages", headers={**self.csrf(first), "Idempotency-Key": "keep"},
                       json={"recipient": suite.PHONE, "text": "still here"})
        with self.fixture.client() as second:       # a new process on the same database file
            second.cookies.set("hp_session", session)
            self.assertEqual(second.get("/v1/status").json()["workspace"], "studio")
            self.assertEqual([row["text"] for row in second.get("/v1/activity/sms").json()], ["still here"])
            second.cookies.clear()
            self.assertEqual(second.post("/v1/auth/login", json={"username": "owner", "password": PASSWORD}).status_code, 200)
            self.assertFalse(second.get("/v1/auth/state").json()["setup_required"])

    def test_the_server_command_recovers_a_lost_password_and_signs_everyone_out(self):
        with self.fresh() as client:
            self.setup_account(client)
            self.assertEqual(client.get("/v1/status").status_code, 200)
            env = {"HTTPPHONE_DB": self.fixture.db, "HTTPPHONE_NEW_PASSWORD": OTHER_PASSWORD}
            with mock.patch.dict(os.environ, env):
                self.assertEqual(admin.run(["reset-password", "--username", "owner"]), 0)
                self.assertEqual(admin.run(["reset-password", "--username", "ghost"]), 1)
            self.assertEqual(client.get("/v1/status").status_code, 401)           # old browser session is gone
            client.cookies.clear()
            self.assertEqual(client.post("/v1/auth/login", json={"username": "owner", "password": PASSWORD}).status_code, 401)
            self.assertEqual(client.post("/v1/auth/login", json={"username": "owner", "password": OTHER_PASSWORD}).status_code, 200)
            actions = [row["action"] for row in client.get("/v1/audit").json()]
            self.assertIn("account.password_reset", actions)

    def test_the_command_can_create_the_first_account_and_list_it(self):
        with self.fresh() as client:
            code = accounts.read_setup_code(client.app.state.store)
            env = {"HTTPPHONE_DB": self.fixture.db, "HTTPPHONE_NEW_PASSWORD": PASSWORD}
            with mock.patch.dict(os.environ, env):
                self.assertEqual(admin.run(["setup-code"]), 0)
                self.assertEqual(admin.run(["create", "--username", "ops", "--workspace", "main"]), 0)
                self.assertEqual(admin.run(["list"]), 0)
            self.assertTrue(code)
            self.assertFalse(client.get("/v1/auth/state").json()["setup_required"])
            self.assertEqual(client.post("/v1/auth/login", json={"username": "ops", "password": PASSWORD}).status_code, 200)

    def test_the_admin_key_is_a_second_way_in_when_the_password_is_lost(self):
        with self.fixture.client() as client:
            self.setup_account(client)
            client.cookies.clear()
            self.assertEqual(client.get("/v1/status", headers=suite.A).status_code, 200)

    def test_revoke_other_sessions(self):
        with self.fresh() as client:
            self.setup_account(client)
            other = TestClient(client.app, base_url="http://testserver")
            other.post("/v1/auth/login", json={"username": "owner", "password": PASSWORD})
            revoked = client.post("/v1/auth/sessions/revoke-others", headers=self.csrf(client)).json()
            self.assertEqual(revoked["revoked"], 1)
            self.assertEqual(other.get("/v1/status").status_code, 401)
            self.assertEqual(client.get("/v1/status").status_code, 200)


class SoftwarePasskey:
    """A minimal ES256 authenticator, enough to exercise the real WebAuthn verification code."""

    def __init__(self, rp_id="testserver", origin="http://testserver"):
        self.rp_id, self.origin = rp_id, origin
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.id = os.urandom(32)
        self.count = 0

    def _cose(self):
        point = self.key.public_key().public_numbers()
        return cbor2.dumps({1: 2, 3: -7, -1: 1, -2: point.x.to_bytes(32, "big"), -3: point.y.to_bytes(32, "big")})

    def create(self, options, origin=None):
        client = json.dumps({"type": "webauthn.create", "challenge": options["challenge"], "origin": origin or self.origin,
                             "crossOrigin": False}).encode()
        data = (hashlib.sha256(self.rp_id.encode()).digest() + bytes([0x45]) + (0).to_bytes(4, "big")
                + bytes(16) + len(self.id).to_bytes(2, "big") + self.id + self._cose())
        return {"id": b64(self.id), "rawId": b64(self.id), "type": "public-key", "clientExtensionResults": {},
                "response": {"clientDataJSON": b64(client), "attestationObject": b64(
                    cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": data})), "transports": ["internal"]}}

    def get(self, options, user_handle=b"", origin=None, key=None):
        self.count += 1
        client = json.dumps({"type": "webauthn.get", "challenge": options["challenge"], "origin": origin or self.origin,
                             "crossOrigin": False}).encode()
        data = hashlib.sha256(self.rp_id.encode()).digest() + bytes([0x05]) + self.count.to_bytes(4, "big")
        signature = (key or self.key).sign(data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {"id": b64(self.id), "rawId": b64(self.id), "type": "public-key", "clientExtensionResults": {},
                "response": {"clientDataJSON": b64(client), "authenticatorData": b64(data), "signature": b64(signature),
                             "userHandle": b64(user_handle)}}


class PasskeyTests(Base):
    def register(self, client, authenticator, name="Laptop"):
        issued = client.post("/v1/auth/passkeys/options", headers=self.csrf(client)).json()
        credential = authenticator.create(issued["options"])
        return client.post("/v1/auth/passkeys", headers=self.csrf(client),
                           json={**credential, "challenge_id": issued["challenge_id"], "name": name})

    def sign_in(self, client, authenticator, **kwargs):
        issued = client.post("/v1/auth/passkey/options").json()
        credential = authenticator.get(issued["options"], **kwargs)
        return client.post("/v1/auth/passkey/login", json={**credential, "challenge_id": issued["challenge_id"]}), issued

    def test_register_then_sign_in_with_a_passkey_and_no_password(self):
        with self.fresh() as client:
            self.setup_account(client)
            device = SoftwarePasskey()
            made = self.register(client, device)
            self.assertEqual(made.status_code, 201, made.text)
            self.assertEqual([key["name"] for key in client.get("/v1/auth/account").json()["passkeys"]], ["Laptop"])
            self.assertTrue(client.get("/v1/auth/state").json()["passkeys"])
            client.post("/v1/auth/logout", headers=self.csrf(client))
            client.cookies.clear()
            response, _ = self.sign_in(client, device)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["method"], "passkey")
            self.assertEqual(client.get("/v1/status").json()["workspace"], "main")

    def test_registering_needs_a_session_the_csrf_token_and_a_matching_origin(self):
        with self.fresh() as client:
            self.setup_account(client)
            device = SoftwarePasskey()
            issued = client.post("/v1/auth/passkeys/options", headers=self.csrf(client)).json()
            credential = {**device.create(issued["options"]), "challenge_id": issued["challenge_id"]}
            self.assertEqual(client.post("/v1/auth/passkeys", json=credential).status_code, 403)  # no CSRF token
            wrong_site = {**SoftwarePasskey(origin="https://evil.example").create(issued["options"], "https://evil.example"),
                          "challenge_id": issued["challenge_id"]}
            self.assertEqual(client.post("/v1/auth/passkeys", headers=self.csrf(client), json=wrong_site).status_code, 400)
            client.cookies.clear()
            self.assertEqual(client.post("/v1/auth/passkeys/options").status_code, 401)

    def test_a_passkey_response_cannot_be_replayed_or_forged(self):
        with self.fresh() as client:
            self.setup_account(client)
            device = SoftwarePasskey()
            self.register(client, device)
            client.cookies.clear()
            issued = client.post("/v1/auth/passkey/options").json()
            signed = {**device.get(issued["options"]), "challenge_id": issued["challenge_id"]}
            self.assertEqual(client.post("/v1/auth/passkey/login", json=dict(signed)).status_code, 200)
            client.cookies.clear()
            self.assertEqual(client.post("/v1/auth/passkey/login", json=dict(signed)).status_code, 400)  # challenge is single use
            other = SoftwarePasskey()
            other.id = device.id  # same credential id, different private key
            forged, _ = self.sign_in(client, other)
            self.assertEqual(forged.status_code, 401)
            unknown, _ = self.sign_in(client, SoftwarePasskey())
            self.assertEqual(unknown.status_code, 401)
            phish, _ = self.sign_in(client, device, origin="https://evil.example")
            self.assertEqual(phish.status_code, 401)

    def test_removing_a_passkey_stops_it_working_and_the_password_still_does(self):
        with self.fresh() as client:
            self.setup_account(client)
            device = SoftwarePasskey()
            self.register(client, device)
            key = client.get("/v1/auth/account").json()["passkeys"][0]["id"]
            self.assertEqual(client.delete(f"/v1/auth/passkeys/{key}", headers=self.csrf(client)).status_code, 204)
            self.assertEqual(client.delete(f"/v1/auth/passkeys/{key}", headers=self.csrf(client)).status_code, 404)
            client.cookies.clear()
            self.assertEqual(self.sign_in(client, device)[0].status_code, 401)
            self.assertEqual(client.post("/v1/auth/login", json={"username": "owner", "password": PASSWORD}).status_code, 200)

    def test_a_passkey_belongs_to_one_account_only(self):
        with self.fresh() as client:
            self.setup_account(client)
            accounts.create_account(client.app.state.store, "second", "second", OTHER_PASSWORD, one_per_workspace=False)
            device = SoftwarePasskey()
            self.register(client, device)
            mine = client.get("/v1/auth/account").json()["passkeys"][0]["id"]
            other = TestClient(client.app, base_url="http://testserver")
            other.post("/v1/auth/login", json={"username": "second", "password": OTHER_PASSWORD})
            self.assertEqual(other.delete(f"/v1/auth/passkeys/{mine}", headers=self.csrf(other)).status_code, 404)
            self.assertEqual(other.get("/v1/auth/account").json()["passkeys"], [])
            response, _ = self.sign_in(other, device)
            self.assertEqual(response.json()["username"], "owner")

    def test_a_passkey_that_survives_a_restart_still_signs_in(self):
        device = SoftwarePasskey()
        with self.fresh() as client:
            self.setup_account(client)
            self.register(client, device)
        with self.fresh() as client:
            response, _ = self.sign_in(client, device)
            self.assertEqual(response.status_code, 200, response.text)


if __name__ == "__main__":
    unittest.main()
