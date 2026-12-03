"""Portal sign-in: administrator accounts, server-side sessions, passkeys and the first-run setup code.

API keys (``hp_...``) stay the way servers call the API. People use an account instead, so nobody has to keep a
long secret in a browser, and a lost password is recovered on the server with ``python -m httpphone.admin``.

Everything that must survive a restart (accounts, sessions, passkeys) is in the database. Only in-flight passkey
challenges and failed-attempt counters live in memory, which is the right place for short-lived, single-process state.
"""

import json
import os
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from threading import BoundedSemaphore

from argon2 import PasswordHasher
from argon2 import exceptions as argon_errors

from .config import digest
from .store import Actor, Problem

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL,
    username TEXT NOT NULL COLLATE NOCASE UNIQUE, password_hash TEXT NOT NULL,
    created REAL NOT NULL, updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS accounts_workspace ON accounts(workspace);
CREATE TABLE IF NOT EXISTS sessions (
    id_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    workspace TEXT NOT NULL, csrf TEXT NOT NULL, method TEXT NOT NULL,
    created REAL NOT NULL, last_seen REAL NOT NULL, expires REAL NOT NULL,
    address TEXT NOT NULL DEFAULT '', agent TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS sessions_account ON sessions(account_id);
CREATE TABLE IF NOT EXISTS passkeys (
    id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    credential_id BLOB NOT NULL UNIQUE, public_key BLOB NOT NULL, sign_count INTEGER NOT NULL,
    name TEXT NOT NULL, created REAL NOT NULL, last_used REAL
);
CREATE INDEX IF NOT EXISTS passkeys_account ON passkeys(account_id);
"""

SESSION_IDLE_SECONDS = 7 * 86400     # signed out after a week without use
SESSION_MAX_SECONDS = 30 * 86400     # and always after thirty days
TOUCH_SECONDS = 60                   # how often "last seen" is written
MIN_PASSWORD = 12
MAX_PASSWORD = 128
MAX_PASSKEYS = 10
CHALLENGE_SECONDS = 300
USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{2,39}$")
WORKSPACE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
DEFAULT_WORKSPACE = "main"

# Argon2id with the library's current recommended parameters. Tests swap in a cheap hasher.
HASHER = PasswordHasher()
# Encoded Argon2id dummy with the same parameters as the default hasher. It is not
# an account credential; keeping it precomputed avoids allocating 64 MiB on import.
_DUMMY = ("$argon2id$v=19$m=65536,t=3,p=4$WhyFjQ1wfgNvXQsY3lNHVw"
          "$HOKBk4PMucjyL7WkqWltmWCF7TF9zpbTzK+bzL99K6k")
_PASSWORD_SLOT = BoundedSemaphore(1)


@contextmanager
def _password_slot():
    """Fail fast if a memory-intensive password operation is already running."""
    if not _PASSWORD_SLOT.acquire(blocking=False):
        raise Problem(503, "Password service is busy. Try again shortly.", {"Retry-After": "1"})
    try:
        yield
    finally:
        _PASSWORD_SLOT.release()


def _hash_password(password):
    with _password_slot():
        return HASHER.hash(password)

# Passwords people actually pick. Not a breach corpus: the point is to refuse the obvious ones offline.
COMMON = frozenset("""
password passw0rd password1 password12 password123 password1234 passwordpassword 123456789012 1234567890123
qwertyuiopas qwertyuiop12 qwertyuiop123 qwerty123456 qwertyasdfgh asdfghjkl123 iloveyou1234 letmein12345
welcome12345 administrator adminadmin1 admin1234567 adminpassword changeme1234 changemenow1 123456123456
abcdefghijkl abc123abc123 111111111111 000000000000 123123123123 trustno1trustno1 monkey123456 dragon123456
httpphone1234 httpphonepassword gatewaypassword
""".split())


def clean_username(raw: str) -> str:
    name = (raw or "").strip().lower()
    if not USERNAME.fullmatch(name):
        raise Problem(422, "Username: 3-40 letters, digits, dot, dash or underscore, starting with a letter or digit")
    return name


def check_password(password: str, username: str = "") -> None:
    """Raise a 422 that tells the person what to change; length beats complexity rules."""
    if len(password) < MIN_PASSWORD:
        raise Problem(422, f"Use at least {MIN_PASSWORD} characters. A few random words work well.")
    if len(password) > MAX_PASSWORD:
        raise Problem(422, f"Use at most {MAX_PASSWORD} characters")
    lowered = password.lower()
    if lowered in COMMON or lowered.rstrip("0123456789!@#$.") in COMMON:
        raise Problem(422, "That password is too common. Pick something only you would think of.")
    if username and username.lower() in lowered:
        raise Problem(422, "Do not put your username in the password")
    if len(set(password)) < 5:
        raise Problem(422, "That password repeats too much. Pick a longer, more varied one.")


# ---------------------------------------------------------------------------------------------------------
# Setup code: proves the person opening a brand new server is the person who runs it.
# ---------------------------------------------------------------------------------------------------------

def setup_code_path(store) -> Path:
    return Path(store.settings.db).resolve().parent / "setup-code.txt"


def account_count(db) -> int:
    return db.execute("SELECT count(*) FROM accounts").fetchone()[0]


def setup_needed(store) -> bool:
    with store.connection() as db:
        return account_count(db) == 0


def ensure_setup_code(store) -> Path | None:
    """While no account exists keep a one-time code in a 0600 file beside the database. Returns its path."""
    path = setup_code_path(store)
    if not setup_needed(store):
        path.unlink(missing_ok=True)
        return None
    if not path.exists() or not path.read_text().strip():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write("-".join(secrets.token_hex(2) for _ in range(4)) + "\n")
    return path


def read_setup_code(store) -> str:
    try:
        return setup_code_path(store).read_text().strip()
    except OSError:
        return ""


def same_secret(a: str, b: str) -> bool:
    import hmac
    return bool(a) and hmac.compare_digest(digest(a), digest(b))


# ---------------------------------------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------------------------------------

def default_workspace(store) -> str:
    settings = store.settings
    if settings.live_workspace:
        return settings.live_workspace
    if len(settings.bootstrap) == 1:
        return next(iter(settings.bootstrap))
    return DEFAULT_WORKSPACE


def create_account(store, workspace, username, password, by=None, one_per_workspace=True):
    username = clean_username(username)
    if not WORKSPACE.fullmatch(workspace or ""):
        raise Problem(422, "Workspace name is not valid")
    check_password(password, username)
    account_id = uuid.uuid4().hex
    now = time.time()
    password_hash = _hash_password(password)
    try:
        with store.connection(True) as db:
            if one_per_workspace and db.execute("SELECT 1 FROM accounts WHERE workspace=?", (workspace,)).fetchone():
                raise Problem(409, "This workspace already has a sign-in. Reset its password on the server instead.")
            db.execute("INSERT INTO accounts VALUES (?,?,?,?,?,?)",
                       (account_id, workspace, username, password_hash, now, now))
            store.audit(db, workspace, by, "account.create", username)
    except sqlite3.IntegrityError as error:
        raise Problem(409, "That username is taken") from error
    return {"id": account_id, "workspace": workspace, "username": username}


def find_account(db, username):
    return db.execute("SELECT * FROM accounts WHERE username=?", ((username or "").strip().lower(),)).fetchone()


def verify_login(store, username, password):
    """The account for a correct username and password. Unknown names cost the same time as wrong passwords."""
    with store.connection() as db:
        account = find_account(db, username)
    replacement = None
    with _password_slot():
        try:
            HASHER.verify(account["password_hash"] if account else _DUMMY, password or "")
        except (argon_errors.VerifyMismatchError, argon_errors.InvalidHashError, argon_errors.VerificationError):
            account = None
        if not account:
            raise Problem(401, "Wrong username or password")
        if HASHER.check_needs_rehash(account["password_hash"]):
            replacement = HASHER.hash(password)
    if replacement:
        with store.connection(True) as db:
            db.execute("UPDATE accounts SET password_hash=? WHERE id=? AND password_hash=?",
                       (replacement, account["id"], account["password_hash"]))
    return account


def change_password(store, account_id, current, new, keep_session=None, by=None):
    """Re-authenticates with the current password, then signs every other browser out."""
    with store.connection() as db:
        account = db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
    if not account:
        raise Problem(404, "Account not found")
    try:
        with _password_slot():
            HASHER.verify(account["password_hash"], current or "")
    except (argon_errors.VerifyMismatchError, argon_errors.InvalidHashError, argon_errors.VerificationError):
        raise Problem(403, "Your current password is not correct") from None
    set_password(store, account["id"], account["workspace"], account["username"], new, keep_session, by, "account.password")


def set_password(store, account_id, workspace, username, new, keep_session=None, by=None, action="account.password"):
    check_password(new, username)
    password_hash = _hash_password(new)
    with store.connection(True) as db:
        db.execute("UPDATE accounts SET password_hash=?, updated=? WHERE id=?", (password_hash, time.time(), account_id))
        if keep_session:
            db.execute("DELETE FROM sessions WHERE account_id=? AND id_hash!=?", (account_id, keep_session))
        else:
            db.execute("DELETE FROM sessions WHERE account_id=?", (account_id,))
        store.audit(db, workspace, by, action, username)


def reset_password(store, username, new, by=None):
    """Operator recovery (command line, on the server). Signs every browser out."""
    with store.connection() as db:
        account = find_account(db, username)
    if not account:
        raise Problem(404, "No account has that username")
    set_password(store, account["id"], account["workspace"], account["username"], new, None, by, "account.password_reset")
    return dict(account)


def accounts(store):
    with store.connection() as db:
        return [dict(row) for row in db.execute("SELECT id,workspace,username,created FROM accounts ORDER BY created")]


# ---------------------------------------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------------------------------------

def start_session(store, account, method, address="", agent=""):
    """A fresh session id for every sign-in (never reused from before authentication)."""
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    now = time.time()
    with store.connection(True) as db:
        db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?)", (
            digest(token), account["id"], account["workspace"], csrf, method, now, now, now + SESSION_MAX_SECONDS,
            address[:64], agent[:160]))
        store.audit(db, account["workspace"], Actor(f"user:{account['username']}", address), "auth.login", method)
    return token, csrf


def read_session(store, token):
    """The live session for a cookie value, or None. Idle and absolute expiry are enforced here."""
    if not token or len(token) > 128:
        return None
    key = digest(token)
    now = time.time()
    with store.connection() as db:
        row = db.execute(
            """SELECT s.id_hash,s.account_id,s.workspace,s.csrf,s.method,s.created,s.last_seen,s.expires,a.username
               FROM sessions s JOIN accounts a ON a.id=s.account_id WHERE s.id_hash=?""", (key,)
        ).fetchone()
    if not row:
        return None
    if row["expires"] <= now or row["last_seen"] + SESSION_IDLE_SECONDS <= now:
        end_session(store, token)
        return None
    if now - row["last_seen"] > TOUCH_SECONDS:
        try:
            with store.connection(True) as db:
                db.execute("UPDATE sessions SET last_seen=? WHERE id_hash=?", (now, key))
        except Problem:
            pass  # a busy database must not sign anyone out; the next request writes it
    return dict(row)


def end_session(store, token):
    if token:
        with store.connection(True) as db:
            db.execute("DELETE FROM sessions WHERE id_hash=?", (digest(token),))


def end_other_sessions(store, account_id, keep_hash, workspace, by=None):
    with store.connection(True) as db:
        count = db.execute("DELETE FROM sessions WHERE account_id=? AND id_hash!=?", (account_id, keep_hash)).rowcount
        store.audit(db, workspace, by, "auth.sessions_revoked", detail=f"count={count}")
    return count


def sessions_for(store, account_id, current_hash):
    with store.connection() as db:
        return [{**dict(row), "current": row["id_hash"] == current_hash} for row in db.execute(
            "SELECT id_hash,method,created,last_seen,address,agent FROM sessions WHERE account_id=? ORDER BY last_seen DESC",
            (account_id,))]


# ---------------------------------------------------------------------------------------------------------
# Passkeys (WebAuthn)
# ---------------------------------------------------------------------------------------------------------

class Challenges:
    """Single-use, short-lived WebAuthn challenges. A restart only abandons ceremonies already in flight."""

    def __init__(self, limit=1000):
        self.limit = limit
        self.items: dict[str, tuple[float, str, str, bytes]] = {}

    def issue(self, purpose: str, subject: str, challenge: bytes) -> str:
        now = time.monotonic()
        for key in [key for key, item in self.items.items() if item[0] <= now]:
            del self.items[key]
        if len(self.items) >= self.limit:
            raise Problem(503, "Too many sign-ins in progress; retry shortly")
        token = secrets.token_urlsafe(18)
        self.items[token] = (now + CHALLENGE_SECONDS, purpose, subject, challenge)
        return token

    def take(self, token: str, purpose: str) -> tuple[str, bytes]:
        item = self.items.pop(token or "", None)
        if not item or item[0] <= time.monotonic() or item[1] != purpose:
            raise Problem(400, "That passkey request expired. Start again.")
        return item[2], item[3]


def passkey_list(store, account_id):
    with store.connection() as db:
        return [dict(row) for row in db.execute(
            "SELECT id,name,created,last_used FROM passkeys WHERE account_id=? ORDER BY created", (account_id,))]


def passkeys_exist(store) -> bool:
    with store.connection() as db:
        return bool(db.execute("SELECT 1 FROM passkeys LIMIT 1").fetchone())


def registration_options(store, challenges, account, rp_id, rp_name):
    from webauthn import generate_registration_options, options_to_json
    from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
                                          ResidentKeyRequirement, UserVerificationRequirement)

    with store.connection() as db:
        existing = [bytes(row["credential_id"]) for row in db.execute(
            "SELECT credential_id FROM passkeys WHERE account_id=?", (account["account_id"],))]
    if len(existing) >= MAX_PASSKEYS:
        raise Problem(409, f"You can register at most {MAX_PASSKEYS} passkeys. Remove one first.")
    options = generate_registration_options(
        rp_id=rp_id, rp_name=rp_name, user_id=account["account_id"].encode(), user_name=account["username"],
        user_display_name=account["username"],
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED, user_verification=UserVerificationRequirement.REQUIRED),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=item) for item in existing],
    )
    token = challenges.issue("register", account["account_id"], options.challenge)
    return {"challenge_id": token, "options": json.loads(options_to_json(options))}


def register_passkey(store, challenges, account, credential, name, rp_id, origin, by=None):
    from webauthn import verify_registration_response

    subject, challenge = challenges.take(credential.pop("challenge_id", ""), "register")
    if subject != account["account_id"]:
        raise Problem(400, "That passkey request does not belong to this sign-in")
    try:
        verified = verify_registration_response(
            credential=credential, expected_challenge=challenge, expected_rp_id=rp_id, expected_origin=origin,
            require_user_verification=True)
    except Exception as error:  # the library raises many types for malformed or mismatching responses
        raise Problem(400, "The passkey could not be verified") from error
    key_id = uuid.uuid4().hex
    try:
        with store.connection(True) as db:
            if db.execute("SELECT count(*) FROM passkeys WHERE account_id=?", (account["account_id"],)).fetchone()[0] >= MAX_PASSKEYS:
                raise Problem(409, f"You can register at most {MAX_PASSKEYS} passkeys. Remove one first.")
            db.execute("INSERT INTO passkeys VALUES (?,?,?,?,?,?,?,NULL)", (
                key_id, account["account_id"], verified.credential_id, verified.credential_public_key,
                verified.sign_count, name.strip()[:60] or "Passkey", time.time()))
            store.audit(db, account["workspace"], by, "auth.passkey_add", key_id)
    except sqlite3.IntegrityError as error:
        raise Problem(409, "This passkey is already registered") from error
    return {"id": key_id, "name": name.strip()[:60] or "Passkey"}


def delete_passkey(store, account, key_id, by=None):
    with store.connection(True) as db:
        if not db.execute("DELETE FROM passkeys WHERE id=? AND account_id=?", (key_id, account["account_id"])).rowcount:
            raise Problem(404, "Passkey not found")
        store.audit(db, account["workspace"], by, "auth.passkey_remove", key_id)


def authentication_options(challenges, rp_id):
    from webauthn import generate_authentication_options, options_to_json
    from webauthn.helpers.structs import UserVerificationRequirement

    options = generate_authentication_options(rp_id=rp_id, user_verification=UserVerificationRequirement.REQUIRED)
    token = challenges.issue("login", "", options.challenge)
    return {"challenge_id": token, "options": json.loads(options_to_json(options))}


def verify_passkey_login(store, challenges, credential, rp_id, origin):
    """The account whose passkey signed the challenge (usernameless: the credential id finds the account)."""
    from webauthn import verify_authentication_response
    from webauthn.helpers import base64url_to_bytes

    _, challenge = challenges.take(credential.pop("challenge_id", ""), "login")
    try:
        raw_id = base64url_to_bytes(str(credential.get("rawId") or credential.get("id") or ""))
    except Exception as error:
        raise Problem(401, "That passkey is not registered here") from error
    with store.connection() as db:
        key = db.execute(
            """SELECT p.id AS key_id,p.public_key,p.sign_count,a.* FROM passkeys p JOIN accounts a ON a.id=p.account_id
               WHERE p.credential_id=?""", (raw_id,)).fetchone()
    if not key:
        raise Problem(401, "That passkey is not registered here")
    try:
        verified = verify_authentication_response(
            credential=credential, expected_challenge=challenge, expected_rp_id=rp_id, expected_origin=origin,
            credential_public_key=bytes(key["public_key"]), credential_current_sign_count=key["sign_count"],
            require_user_verification=True)
    except Exception as error:
        raise Problem(401, "The passkey could not be verified") from error
    with store.connection(True) as db:
        db.execute("UPDATE passkeys SET sign_count=?, last_used=? WHERE id=?",
                   (verified.new_sign_count, time.time(), key["key_id"]))
    return {name: key[name] for name in ("id", "workspace", "username", "created", "updated", "password_hash")}
