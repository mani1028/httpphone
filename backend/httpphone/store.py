import json
import math
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import NamedTuple

from .config import Settings, digest
from .vault import Vault

KEY_PREFIX = "hp_"
AUDIT_RETENTION_DAYS = 365
WEBHOOK_RETRY_BASE_SECONDS = 5


# (select unsealed values, update one) for each column that HTTPPHONE_DATA_KEY protects. Adding a protected
# column means adding a pair here and sealing the value where it is written.
SEAL_BATCH_ROWS = 128
SEAL_STATEMENTS = (
    ("SELECT workspace AS k,secret AS v FROM workspace_webhooks WHERE secret!='' AND secret NOT LIKE 'enc:v1:%'",
     "UPDATE workspace_webhooks SET secret=? WHERE workspace=?"),
    ("SELECT id AS k,body AS v FROM jobs WHERE body!='' AND body NOT LIKE 'enc:v1:%'",
     "UPDATE jobs SET body=? WHERE id=?"),
    ("SELECT rowid AS k,message AS v FROM inbound WHERE message!='' AND message NOT LIKE 'enc:v1:%'",
     "UPDATE inbound SET message=? WHERE rowid=?"),
    ("SELECT id AS k,body AS v FROM webhook_outbox WHERE body!='' AND body NOT LIKE 'enc:v1:%'",
     "UPDATE webhook_outbox SET body=? WHERE id=?"),
)


class Actor(NamedTuple):
    """Who performed an action and from where; recorded in the audit log."""
    id: str
    address: str = ""

# Workspace admins may override the default (HTTPPHONE_LIMIT_PER_MINUTE) between 1 and this many requests a minute.
MAX_LIMIT_PER_MINUTE = 120
KEEP = object()

ACTIVE = {"queued", "dispatching", "provider_accepted", "sent", "ringing", "answered", "unknown"}
FINAL = {"received", "read", "delivered", "failed", "completed", "cancelled", "expired"}
TRANSITIONS = {
    "queued": {"dispatching", "cancelled", "expired", "failed"},
    "dispatching": ACTIVE - {"queued", "dispatching"} | FINAL,
    "provider_accepted": {"sent", "delivered", "ringing", "answered", "completed", "failed", "unknown"},
    "sent": {"delivered", "failed", "unknown"},
    "ringing": {"answered", "completed", "failed", "unknown"},
    "answered": {"completed", "failed", "unknown"},
    "unknown": {"provider_accepted", "sent", "delivered", "ringing", "answered", "completed", "failed"},
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS whatsapp_receipts (
    workspace TEXT, provider TEXT, ref TEXT, status TEXT, created REAL,
    PRIMARY KEY(workspace,provider,ref,status)
);
CREATE TABLE IF NOT EXISTS server_secrets (
    name TEXT PRIMARY KEY, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS keys (
    token_hash TEXT PRIMARY KEY, id TEXT UNIQUE NOT NULL,
    workspace TEXT NOT NULL, name TEXT NOT NULL, scope TEXT NOT NULL,
    device TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL, secret_ciphertext TEXT
);
CREATE TABLE IF NOT EXISTS preferences (
    workspace TEXT PRIMARY KEY, sms INTEGER NOT NULL, voice INTEGER NOT NULL,
    limit_per_minute INTEGER
);
CREATE TABLE IF NOT EXISTS consents (
    workspace TEXT NOT NULL, recipient TEXT NOT NULL, channel TEXT NOT NULL,
    evidence TEXT NOT NULL, updated REAL NOT NULL,
    PRIMARY KEY (workspace, recipient, channel)
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, channel TEXT NOT NULL,
    provider TEXT NOT NULL, recipient TEXT NOT NULL, body TEXT NOT NULL,
    agent TEXT NOT NULL, sim_slot INTEGER, status TEXT NOT NULL,
    provider_ref TEXT NOT NULL DEFAULT '', call_uuid TEXT NOT NULL DEFAULT '',
    media_url TEXT NOT NULL DEFAULT '', idem TEXT NOT NULL, fingerprint TEXT NOT NULL,
    created REAL NOT NULL, updated REAL NOT NULL, expires REAL NOT NULL,
    UNIQUE(workspace, idem)
);
CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(channel, status, created);
CREATE INDEX IF NOT EXISTS jobs_history ON jobs(workspace, channel, created DESC);
CREATE INDEX IF NOT EXISTS jobs_rate ON jobs(workspace, created DESC);
CREATE INDEX IF NOT EXISTS jobs_provider_ref ON jobs(workspace, provider, provider_ref);
CREATE TABLE IF NOT EXISTS inbound (
    workspace TEXT NOT NULL, device TEXT NOT NULL, event TEXT NOT NULL,
    sender TEXT NOT NULL, message TEXT NOT NULL, received_at TEXT NOT NULL, created REAL NOT NULL,
    PRIMARY KEY (workspace, device, event)
);
CREATE INDEX IF NOT EXISTS inbound_history ON inbound(workspace, created DESC);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    status TEXT NOT NULL, detail TEXT NOT NULL, created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS events_job ON events(job_id, id);
CREATE TABLE IF NOT EXISTS deliveries (
    event_id INTEGER PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE,
    attempt INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending'
);
CREATE INDEX IF NOT EXISTS deliveries_pending_due ON deliveries(due,event_id) WHERE status='pending';
CREATE TABLE IF NOT EXISTS workspace_webhooks (
    workspace TEXT PRIMARY KEY, url TEXT NOT NULL, secret TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS device_webhooks (
    workspace TEXT NOT NULL, device TEXT NOT NULL, url TEXT NOT NULL, secret TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (workspace, device)
);
CREATE TABLE IF NOT EXISTS webhook_outbox (
    id INTEGER PRIMARY KEY, workspace TEXT NOT NULL, body TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending'
);
CREATE INDEX IF NOT EXISTS webhook_outbox_due ON webhook_outbox(status, due, id);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY, ts REAL NOT NULL, workspace TEXT NOT NULL, actor TEXT NOT NULL,
    action TEXT NOT NULL, target TEXT NOT NULL DEFAULT '', address TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS audit_workspace ON audit_log(workspace, id DESC);
"""


class Problem(Exception):
    def __init__(self, status: int, detail: str, headers: dict[str, str] | None = None):
        self.status = status
        self.detail = detail
        self.headers = headers
        super().__init__(detail)


class GatewayConnection(sqlite3.Connection):
    webhook_ready = False


class Store:
    busy_timeout_seconds = 5

    def __init__(self, settings: Settings):
        self.settings = settings
        self.vault = Vault(settings.data_key)
        self.webhook_committed = None

    @staticmethod
    def mask(number):
        """A recipient number safe to keep in the audit log: country prefix and last digits only."""
        return number[:3] + "•" * max(0, len(number) - 7) + number[-4:] if len(number) > 8 else "•" * len(number)

    @staticmethod
    def audit(db, workspace, by, action, target="", detail=""):
        """Append to the audit log inside the caller's transaction. No-op when the caller is internal (`by` None)."""
        if by is None:
            return
        db.execute(
            "INSERT INTO audit_log(ts,workspace,actor,action,target,address,detail) VALUES (?,?,?,?,?,?,?)",
            (time.time(), workspace, by.id, action, target[:120], by.address[:64], detail[:200]),
        )

    def audit_log(self, workspace, limit, offset):
        with self.connection() as db:
            return [dict(row) for row in db.execute(
                """SELECT id,ts,actor,action,target,address,detail FROM audit_log WHERE workspace=?
                   ORDER BY id DESC LIMIT ? OFFSET ?""", (workspace, limit, offset)
            )]

    def seal_existing(self):
        """Encrypt values written before HTTPPHONE_DATA_KEY was set. Idempotent; a no-op without a key."""
        if not self.vault.enabled:
            return
        with self.connection(True) as db:
            for read, write in SEAL_STATEMENTS:
                # Visit each rowid once; do not load the whole plaintext history into Python.
                after = None
                query = read.replace("SELECT ", "SELECT rowid AS position,", 1)
                while True:
                    page = query + (" AND rowid>?" if after is not None else "") + " ORDER BY rowid LIMIT ?"
                    args = (after, SEAL_BATCH_ROWS) if after is not None else (SEAL_BATCH_ROWS,)
                    rows = db.execute(page, args).fetchall()
                    if not rows:
                        break
                    db.executemany(write, ((self.vault.seal(row["v"]), row["k"]) for row in rows))
                    after = rows[-1]["position"]

    def readable(self, row):
        """A job row as a dict with its message text decrypted."""
        job = dict(row)
        if job["provider"] in {"meta", "openwa"} and job["media_url"]:
            content = json.loads(self.vault.open(job["media_url"]))
            if "template" in content:
                job["template"] = content["template"]
            else:
                job["media"] = content
        job["body"] = self.vault.open(job["body"])
        return job

    @contextmanager
    def connection(self, write=False):
        db = sqlite3.connect(self.settings.db, timeout=self.busy_timeout_seconds, factory=GatewayConnection)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")  # a committed write survives a crash or power loss
            db.execute("PRAGMA temp_store=MEMORY")  # sorts and temp tables stay in RAM instead of temp files
            db.execute("PRAGMA cache_size=-4000")  # up to 4 MiB page cache per short-lived connection
            db.execute("PRAGMA mmap_size=67108864")  # read pages through the OS page cache (up to 64 MiB)
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except sqlite3.OperationalError as error:
            db.rollback()
            if "locked" in str(error) or "busy" in str(error):
                # Write contention under load is retryable, not a server fault.
                raise Problem(503, "Gateway is busy; retry shortly") from error
            raise
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
        notify = self.webhook_committed
        if write and db.webhook_ready and notify is not None:
            notify()

    def initialize(self):
        with self.connection() as db:
            verdict = [row[0] for row in db.execute("PRAGMA quick_check")]
            if verdict != ["ok"]:
                raise RuntimeError(
                    f"The database {self.settings.db} failed its integrity check ({verdict[0]}). Not starting, so nothing "
                    f"is written over it. Restore the newest good file from {self.settings.backups} "
                    "(see docs/DEPLOYMENT.md, Backups and restore).")
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(preferences)")}
            if "limit_per_minute" not in columns:
                db.execute("ALTER TABLE preferences ADD COLUMN limit_per_minute INTEGER")
            if "whatsapp" not in columns:
                db.execute("ALTER TABLE preferences ADD COLUMN whatsapp INTEGER NOT NULL DEFAULT 1")
            from .business import initialize
            initialize(db)
            from .handset import SCHEMA as HANDSET_SCHEMA, migrate as migrate_handsets
            db.executescript(HANDSET_SCHEMA)
            migrate_handsets(db)
            key_columns = {row["name"] for row in db.execute("PRAGMA table_info(keys)")}
            if "device" not in key_columns:
                db.execute("ALTER TABLE keys ADD COLUMN device TEXT NOT NULL DEFAULT ''")
            if "secret_ciphertext" not in key_columns:
                db.execute("ALTER TABLE keys ADD COLUMN secret_ciphertext TEXT")
            from .accounts import SCHEMA as ACCOUNT_SCHEMA
            db.executescript(ACCOUNT_SCHEMA)
        self.seal_existing()
        with self.connection(True) as db:
            # Databases that added device with ALTER TABLE stored it after created. An older
            # positional INSERT wrote those two values in reverse order on that schema.
            db.execute("""UPDATE keys SET device=created, created=CAST(device AS REAL)
                WHERE typeof(created)='text'
                AND (created='' OR (length(created)=32 AND created NOT GLOB '*[^0-9a-f]*'))
                AND device NOT GLOB '*[^0-9.]*'
                AND CAST(device AS REAL) > 0""")
            for row in db.execute("""SELECT id,status FROM jobs
                    WHERE provider IN ('plivo','msg91','msg91_whatsapp')
                    AND status IN ('queued','dispatching','provider_accepted','ringing','answered','sent')""").fetchall():
                status = "cancelled" if row["status"] == "queued" else "unknown"
                self._transition(db, row["id"], status, "Delivery provider removed")
            for row in db.execute("SELECT id FROM jobs WHERE status='dispatching'").fetchall():
                self._transition(db, row["id"], "unknown", "Interrupted during provider submission")

    def authenticate(self, token):
        workspace, scope, _, _ = self.authenticate_actor(token)
        return workspace, scope

    def authenticate_actor(self, token):
        """(workspace, scope, actor id) for a bearer key; the actor id names the key, never the secret."""
        import hmac

        if not token or len(token) > 256:
            raise Problem(401, "Supply a valid Bearer key")
        token_hash = digest(token)
        for workspace, secret in self.settings.bootstrap.items():
            if hmac.compare_digest(token_hash, digest(secret)):
                return workspace, "admin", f"bootstrap:{workspace}", ""
        with self.connection() as db:
            row = db.execute(
                "SELECT id,workspace,scope,device FROM keys WHERE token_hash=?", (token_hash,)
            ).fetchone()
            if not row or not self.workspace_active(db, row["workspace"]):
                raise Problem(401, "Supply a valid Bearer key")
        return row["workspace"], row["scope"], f"key:{row['id']}", row["device"] or ""

    def workspace_active(self, db, workspace):
        """A workspace exists if the operator configured an administrator key for it or someone created its sign-in."""
        return workspace in self.settings.bootstrap or bool(
            db.execute("SELECT 1 FROM accounts WHERE workspace=? LIMIT 1", (workspace,)).fetchone())

    def keys(self, workspace):
        with self.connection() as db:
            return [self._key_metadata(row) for row in db.execute(
                """SELECT id,name,scope,device,created,secret_ciphertext IS NOT NULL AS secret_recoverable
                   FROM keys WHERE workspace=? ORDER BY created DESC""", (workspace,)
            )]

    def _key_metadata(self, row):
        return {**dict(row), "secret_recoverable": self.vault.enabled and bool(row["secret_recoverable"])}

    @staticmethod
    def _ensure_key_device(db, workspace, device):
        from . import handset
        if device and not handset.phone_exists_in(db, workspace, device):
            raise Problem(422, "Phone not found in this workspace")

    def add_key(self, workspace, name, scope, device="", by=None):
        # Keys issued before the rename start with "a4c_"; authentication goes by hash, so they keep working.
        token = KEY_PREFIX + secrets.token_urlsafe(32)
        key_id = uuid.uuid4().hex
        device = device or ""
        ciphertext = self.vault.seal(token) if self.vault.enabled else None
        with self.connection(True) as db:
            self._ensure_key_device(db, workspace, device)
            db.execute(
                """INSERT INTO keys (token_hash,id,workspace,name,scope,device,created,secret_ciphertext)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (digest(token), key_id, workspace, name, scope, device, time.time(), ciphertext),
            )
            detail = f"scope={scope}" + (f" device={device}" if device else "")
            self.audit(db, workspace, by, "key.create", key_id, detail)
        return {"id": key_id, "token": token, "name": name, "scope": scope, "device": device,
                "secret_recoverable": ciphertext is not None}

    def update_key(self, workspace, key_id, name, scope, device="", by=None):
        device = device or ""
        with self.connection(True) as db:
            self._ensure_key_device(db, workspace, device)
            if not db.execute(
                "UPDATE keys SET name=?, scope=?, device=? WHERE workspace=? AND id=?",
                (name, scope, device, workspace, key_id),
            ).rowcount:
                raise Problem(404, "Key not found")
            detail = f"scope={scope}" + (f" device={device}" if device else "")
            self.audit(db, workspace, by, "key.update", key_id, detail)
            row = db.execute(
                """SELECT id,name,scope,device,created,secret_ciphertext IS NOT NULL AS secret_recoverable
                   FROM keys WHERE workspace=? AND id=?""",
                (workspace, key_id),
            ).fetchone()
        return self._key_metadata(row)

    def reveal_key(self, workspace, key_id, by=None):
        with self.connection(True) as db:
            row = db.execute("SELECT secret_ciphertext,token_hash FROM keys WHERE workspace=? AND id=?",
                             (workspace, key_id)).fetchone()
            if row is None:
                raise Problem(404, "Key not found")
            if not self.vault.enabled:
                raise Problem(409, "Set HTTPPHONE_DATA_KEY to enable API key recovery")
            if not row["secret_ciphertext"]:
                raise Problem(409, "This secret was not saved. Rotate the key to create a recoverable secret.")
            try:
                token = self.vault.open(row["secret_ciphertext"])
            except RuntimeError as error:
                raise Problem(503, "The stored secret could not be decrypted. Check the server's data key.") from error
            if digest(token) != row["token_hash"]:
                raise Problem(503, "The stored secret does not match this API key")
            self.audit(db, workspace, by, "key.reveal", key_id)
        return {"token": token}

    def rotate_key(self, workspace, key_id, by=None):
        token = KEY_PREFIX + secrets.token_urlsafe(32)
        ciphertext = self.vault.seal(token) if self.vault.enabled else None
        with self.connection(True) as db:
            if not db.execute(
                "UPDATE keys SET token_hash=?, secret_ciphertext=? WHERE workspace=? AND id=?",
                (digest(token), ciphertext, workspace, key_id),
            ).rowcount:
                raise Problem(404, "Key not found")
            self.audit(db, workspace, by, "key.rotate", key_id)
            row = db.execute(
                """SELECT id,name,scope,device,created,secret_ciphertext IS NOT NULL AS secret_recoverable
                   FROM keys WHERE workspace=? AND id=?""",
                (workspace, key_id),
            ).fetchone()
        return {**self._key_metadata(row), "token": token}

    def revoke_key(self, workspace, key_id, by=None):
        with self.connection(True) as db:
            if not db.execute("DELETE FROM keys WHERE workspace=? AND id=?", (workspace, key_id)).rowcount:
                raise Problem(404, "Key not found")
            self.audit(db, workspace, by, "key.revoke", key_id)

    def preferences(self, workspace, db=None):
        if db is None:
            with self.connection() as conn:
                return self.preferences(workspace, conn)
        row = db.execute("SELECT sms,voice,whatsapp FROM preferences WHERE workspace=?", (workspace,)).fetchone()
        if not row:
            return {channel: True for channel in ("sms", "voice", "whatsapp")}
        return {channel: bool(row[channel]) for channel in ("sms", "voice", "whatsapp")}

    def set_preferences(self, workspace, sms, voice, whatsapp, limit=KEEP, by=None):
        """Save service switches. `limit` is a per-workspace override; None restores the default, KEEP leaves it."""
        with self.connection(True) as db:
            db.execute(
                """INSERT INTO preferences(workspace,sms,voice,whatsapp) VALUES (?,?,?,?)
                   ON CONFLICT(workspace) DO UPDATE SET sms=excluded.sms, voice=excluded.voice,
                   whatsapp=excluded.whatsapp""",
                (workspace, sms, voice, whatsapp),
            )
            if limit is not KEEP:
                db.execute("UPDATE preferences SET limit_per_minute=? WHERE workspace=?", (limit, workspace))
            self.audit(db, workspace, by, "settings.update", detail=(
                f"sms={int(sms)} voice={int(voice)} whatsapp={int(whatsapp)}"
                + ("" if limit is KEEP else f" limit={limit or 'default'}")))
            return {"sms": sms, "voice": voice, "whatsapp": whatsapp, "limit_per_minute": self.rate_limit(workspace, db)}

    def set_limit(self, workspace, limit, by=None):
        """Change only the sending limit (the default value is stored as "no override"). Returns the effective limit."""
        with self.connection(True) as db:
            db.execute(
                """INSERT INTO preferences(workspace,sms,voice,whatsapp,limit_per_minute) VALUES (?,1,1,1,?)
                   ON CONFLICT(workspace) DO UPDATE SET limit_per_minute=excluded.limit_per_minute""",
                (workspace, None if limit == self.settings.max_per_minute else limit),
            )
            self.audit(db, workspace, by, "settings.update", detail=f"limit={limit}")
            return self.rate_limit(workspace, db)

    def rate_limit(self, workspace, db=None):
        """Requests per minute for this workspace: its override, otherwise the gateway default."""
        if db is None:
            with self.connection() as conn:
                return self.rate_limit(workspace, conn)
        row = db.execute("SELECT limit_per_minute FROM preferences WHERE workspace=?", (workspace,)).fetchone()
        return row["limit_per_minute"] if row and row["limit_per_minute"] else self.settings.max_per_minute

    def rate_usage(self, workspace, db, now=None):
        """(requests counted in the last minute, creation time of the oldest one)."""
        now = time.time() if now is None else now
        return db.execute(
            "SELECT count(*),min(created) FROM jobs WHERE workspace=? AND created>? AND kind NOT IN ('promotion','inbound')",
            (workspace, now - 60),
        ).fetchone()

    def rate_usage_now(self, workspace):
        with self.connection() as db:
            return self.rate_usage(workspace, db)[0]

    def enforce_rate_limit(self, db, workspace, now):
        limit = self.rate_limit(workspace, db)
        used, oldest = self.rate_usage(workspace, db, now)
        if used >= limit:
            wait = max(1, math.ceil((oldest or now) + 60 - now))
            raise Problem(429, f"Workspace rate limit reached ({limit} per minute). Retry in {wait}s.",
                          {"Retry-After": str(wait)})
        return limit

    def consent(self, workspace, recipient, channel, evidence, by=None):
        with self.connection(True) as db:
            self.audit(db, workspace, by, "consent.set" if evidence else "consent.remove",
                       self.mask(recipient), channel)
            if evidence:
                db.execute("INSERT OR REPLACE INTO consents VALUES (?,?,?,?,?)",
                           (workspace, recipient, channel, evidence, time.time()))
            else:
                db.execute("DELETE FROM consents WHERE workspace=? AND recipient=? AND channel=?",
                           (workspace, recipient, channel))

    def consents(self, workspace, limit, offset):
        with self.connection() as db:
            return [dict(row) for row in db.execute(
                """SELECT recipient,channel,evidence,updated FROM consents WHERE workspace=?
                   ORDER BY updated DESC,recipient,channel LIMIT ? OFFSET ?""",
                (workspace, limit, offset),
            )]

    @staticmethod
    def public(row):
        public = {field: row[field] for field in
                  ("id", "channel", "provider", "recipient", "status", "created", "updated", "expires", "kind", "campaign_id", "connection_retries")}
        # Which phone sent or will send a paired-phone job: the phone that claimed it, else the phone it is pinned to.
        public["phone"] = (row["provider_ref"] or row["target_device"]) if row["provider"] == "handset" else ""
        public["phone_claimed"] = row["provider"] == "handset" and bool(row["provider_ref"])
        return public

    def submit(self, workspace, channel, payload, idem):
        now = time.time()
        with self.connection(True) as db:
            fingerprint = digest(json.dumps([channel, payload], sort_keys=True))
            previous = db.execute("SELECT * FROM jobs WHERE workspace=? AND idem=?", (workspace, idem)).fetchone()
            if previous:
                if previous["fingerprint"] != fingerprint:
                    raise Problem(409, "Idempotency key already used for another request")
                return self.public(previous)
            if not self.preferences(workspace, db)[channel]:
                raise Problem(409, "Service is paused")
            self.enforce_rate_limit(db, workspace, now)
            return self.insert_job(db, workspace, channel, payload, idem, fingerprint, now)

    def insert_job(self, db, workspace, channel, payload, idem, fingerprint, now,
                   *, kind="service", campaign_id="", not_before=0):
        job_id = uuid.uuid4().hex
        db.execute(
            """INSERT INTO jobs (id,workspace,channel,provider,recipient,body,agent,sim_slot,status,
               idem,fingerprint,created,updated,expires,kind,campaign_id,not_before,invite,target_device,relay_fallback)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (job_id, workspace, channel, payload["provider"], payload["recipient"], self.vault.seal(payload.get("text", "")),
             payload.get("agent", ""), payload.get("sim_slot"), "queued", idem, fingerprint, now, now,
             now + payload["ttl"], kind, campaign_id, not_before, 1 if payload.get("invite") else 0,
             payload.get("device") or "", 1 if payload.get("relay_fallback") else 0),
        )
        content = {"template": payload["template"]} if payload.get("template") else payload.get("media")
        if content:
            db.execute("UPDATE jobs SET media_url=? WHERE id=?", (self.vault.seal(json.dumps(content)), job_id))
        self._event(db, job_id, "queued", "Request accepted", now)
        return self.public(db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())

    @staticmethod
    def _consented(db, workspace, recipient, channel):
        return db.execute("SELECT 1 FROM consents WHERE workspace=? AND recipient=? AND channel=?",
                          (workspace, recipient, channel)).fetchone()

    def _webhook_target(self, db, workspace, device=""):
        if device:
            row = db.execute(
                "SELECT url,secret,enabled FROM device_webhooks WHERE workspace=? AND device=?",
                (workspace, device),
            ).fetchone()
            if row:
                return (row["url"], self.vault.open(row["secret"])) if row["enabled"] else None
        row = db.execute(
            "SELECT url,secret,enabled FROM workspace_webhooks WHERE workspace=?", (workspace,)
        ).fetchone()
        if row:
            return (row["url"], self.vault.open(row["secret"])) if row["enabled"] else None
        if workspace == self.settings.live_workspace and self.settings.webhook_url:
            return self.settings.webhook_url, self.settings.webhook_secret
        return None

    @staticmethod
    def _job_webhook_device(row):
        if row["target_device"]:
            return row["target_device"]
        if row["provider"] == "handset" and row["provider_ref"]:
            return row["provider_ref"]
        return ""

    @staticmethod
    def _outbox_device(body):
        device = body.get("device")
        if device:
            return device
        delivery_id = body.get("delivery_id", "")
        if delivery_id.startswith("inbound:"):
            parts = delivery_id.split(":")
            if len(parts) >= 4:
                return parts[2]
        return ""

    def webhook_config(self, workspace):
        with self.connection() as db:
            row = db.execute(
                "SELECT url,enabled FROM workspace_webhooks WHERE workspace=?", (workspace,)
            ).fetchone()
            if row:
                default = {"url": row["url"], "enabled": bool(row["enabled"]), "configured": True, "source": "workspace"}
            elif workspace == self.settings.live_workspace and self.settings.webhook_url:
                default = {
                    "url": self.settings.webhook_url, "enabled": True, "configured": True, "source": "environment",
                }
            else:
                default = {"url": "", "enabled": False, "configured": False, "source": ""}
            phones = db.execute(
                """SELECT h.id,h.name,d.url,d.enabled
                   FROM handsets h LEFT JOIN device_webhooks d ON d.workspace=h.workspace AND d.device=h.id
                   WHERE h.workspace=? ORDER BY h.paired DESC,h.name""",
                (workspace,),
            ).fetchall()
            devices = []
            for phone in phones:
                url = phone["url"] or ""
                devices.append({
                    "device": phone["id"],
                    "name": phone["name"],
                    "url": url,
                    "enabled": bool(phone["enabled"]) if url else default["enabled"],
                    "configured": bool(url),
                    "source": "device" if url else "",
                })
            return {**default, "devices": devices}

    def set_webhook(self, workspace, url, secret, enabled=True, by=None):
        from .config import address
        target = address(url, {"https"})
        if not target or len(secret) < 32:
            raise Problem(422, "Webhook requires an HTTPS URL and a secret of at least 32 characters")
        with self.connection(True) as db:
            db.execute(
                "INSERT OR REPLACE INTO workspace_webhooks VALUES (?,?,?,?)",
                (workspace, target, self.vault.seal(secret), 1 if enabled else 0),
            )
            self.audit(db, workspace, by, "webhook.set", target, "enabled" if enabled else "disabled")
        return self.webhook_config(workspace)

    def clear_webhook(self, workspace, by=None):
        with self.connection(True) as db:
            db.execute("DELETE FROM workspace_webhooks WHERE workspace=?", (workspace,))
            self.audit(db, workspace, by, "webhook.clear")

    def set_device_webhook(self, workspace, device, url, secret, enabled=True, by=None):
        from . import handset
        from .config import address
        with self.connection(True) as db:
            if not handset.phone_exists_in(db, workspace, device):
                raise Problem(404, "Phone not found")
            target = address(url, {"https"})
            if not target or len(secret) < 32:
                raise Problem(422, "Webhook requires an HTTPS URL and a secret of at least 32 characters")
            db.execute(
                "INSERT OR REPLACE INTO device_webhooks VALUES (?,?,?,?,?)",
                (workspace, device, target, self.vault.seal(secret), 1 if enabled else 0),
            )
            self.audit(db, workspace, by, "webhook.set", device, "device " + ("enabled" if enabled else "disabled"))

    def clear_device_webhook(self, workspace, device, by=None):
        from . import handset
        with self.connection(True) as db:
            if not handset.phone_exists_in(db, workspace, device):
                raise Problem(404, "Phone not found")
            db.execute("DELETE FROM device_webhooks WHERE workspace=? AND device=?", (workspace, device))
            self.audit(db, workspace, by, "webhook.clear", device, "device")

    def webhook_enabled(self, workspace):
        with self.connection() as db:
            return self._webhook_target(db, workspace) is not None

    def _event(self, db, job_id, status, detail, now):
        event = db.execute("INSERT INTO events(job_id,status,detail,created) VALUES (?,?,?,?)",
                           (job_id, status, detail, now))
        job = db.execute(
            "SELECT workspace,provider,target_device,provider_ref FROM jobs WHERE id=?", (job_id,)
        ).fetchone()
        device = self._job_webhook_device(job) if job else ""
        if job and self._webhook_target(db, job["workspace"], device):
            db.execute("INSERT INTO deliveries(event_id,due) VALUES (?,?)", (event.lastrowid, now))
            db.webhook_ready = True

    def _transition(self, db, job_id, status, detail, provider_ref="", call_uuid=""):
        row = db.execute("SELECT status,call_uuid FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row or (call_uuid and row["call_uuid"] not in ("", call_uuid)):
            return False
        allowed = status in TRANSITIONS.get(row["status"], set())
        now = time.time()
        if not allowed and not provider_ref and not call_uuid:
            return False
        db.execute(
            """UPDATE jobs SET status=?,updated=?,provider_ref=COALESCE(NULLIF(provider_ref,''),?),
               call_uuid=COALESCE(NULLIF(call_uuid,''),?) WHERE id=?""",
            (status if allowed else row["status"], now, provider_ref, call_uuid, job_id),
        )
        if allowed:
            if status in FINAL:
                # Message text stays viewable for HTTPPHONE_MESSAGE_TEXT_DAYS; 0 clears it as soon as the job ends.
                if self.settings.message_text_days:
                    db.execute("UPDATE jobs SET media_url='' WHERE id=?", (job_id,))
                else:
                    db.execute("UPDATE jobs SET body='',media_url='' WHERE id=?", (job_id,))
            self._event(db, job_id, status, detail, now)
        return allowed

    def transition(self, job_id, status, detail, provider_ref="", call_uuid=""):
        with self.connection(True) as db:
            changed = self._transition(db, job_id, status, detail, provider_ref, call_uuid)
            if provider_ref and status == "provider_accepted":
                row = db.execute("SELECT workspace,provider FROM jobs WHERE id=?", (job_id,)).fetchone()
                if row and row["provider"] in {"openwa", "meta"}:
                    from .whatsapp import apply_receipts
                    apply_receipts(self, db, *row, provider_ref)
            return changed

    def defer_android_connection(self, job):
        with self.connection(True) as db:
            current = db.execute(
                "SELECT * FROM jobs WHERE id=? AND provider='android' AND status='dispatching'",
                (job["id"],),
            ).fetchone()
            if not current:
                return
            refusal = self._dispatch_refusal(db, current)
            if refusal:
                self._transition(db, job["id"], *refusal)
                return
            retries = current["connection_retries"] + 1
            now = time.time()
            delay = min(5 * 2 ** min(retries - 1, 4), 60)
            next_attempt = min(now + delay, current["expires"])
            db.execute(
                """UPDATE jobs SET status='queued',updated=?,not_before=?,connection_retries=? WHERE id=?""",
                (now, next_attempt, retries, job["id"]),
            )
            self._event(db, job["id"], "queued", "Phone unreachable before connection; waiting for the gateway", now)

    def claim(self, channel):
        eligible = "FROM jobs WHERE channel=? AND status='queued' AND provider!='handset' AND not_before<=?"
        # Idle workers must not reserve SQLite's single writer. Re-select under the write
        # transaction when work exists, because another request can change the queue.
        with self.connection() as db:
            if not db.execute("SELECT 1 " + eligible + " LIMIT 1", (channel, time.time())).fetchone():
                return None
        with self.connection(True) as db:
            while row := db.execute(
                "SELECT * " + eligible
                + " ORDER BY CASE kind WHEN 'otp' THEN 0 WHEN 'promotion' THEN 2 ELSE 1 END,created,id LIMIT 1",
                (channel, time.time()),
            ).fetchone():
                refusal = self._dispatch_refusal(db, row)
                if refusal:
                    self._transition(db, row["id"], *refusal)
                    continue
                self._transition(db, row["id"], "dispatching", "Submitting to provider")
                return self.readable(row)
            return None

    def _dispatch_refusal(self, db, row):
        if not self.workspace_active(db, row["workspace"]):
            return "cancelled", "Workspace is inactive"
        if row["expires"] <= time.time():
            return "expired", "Dispatch deadline passed"
        if not self.preferences(row["workspace"], db)[row["channel"]]:
            return "cancelled", "Service paused before dispatch"
        if row["kind"] == "otp":
            active = db.execute(
                "SELECT 1 FROM otp_challenges WHERE id=? AND state='pending' AND expires>?",
                (row["id"], time.time()),
            ).fetchone()
            return None if active else ("cancelled", "OTP challenge is closed")
        if row["kind"] == "promotion":
            from .business import marketing_allowed
            campaign = db.execute(
                "SELECT state FROM campaigns WHERE workspace=? AND id=?", (row["workspace"], row["campaign_id"])
            ).fetchone()
            if not campaign or campaign["state"] != "launched":
                return "cancelled", "Campaign stopped before dispatch"
            return None if marketing_allowed(db, row["workspace"], row["recipient"], row["channel"]) else (
                "cancelled", "Promotional opt-in withdrawn"
            )
        # Service traffic on live providers requires recorded recipient consent. A web call nobody is invited to
        # (the developer opens the link) contacts no one, so it needs no consent; an SMS invitation does.
        if row["kind"] == "service" and not (
            row["provider"] == "web" and not row["invite"]
        ):
            if not self._consented(db, row["workspace"], row["recipient"], row["channel"]):
                return "cancelled", "Recipient consent is not recorded"
        return None

    def confirm_dispatch(self, job):
        with self.connection(True) as db:
            refusal = self._dispatch_refusal(db, job)
            if refusal:
                self._transition(db, job["id"], *refusal)
                return False
            return True

    def get(self, job_id, workspace=None, channel=None):
        with self.connection() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row or (workspace is not None and row["workspace"] != workspace) or (
                channel is not None and row["channel"] != channel
            ):
                raise Problem(404, "Activity not found")
            return self.readable(row)

    def metrics(self, workspace):
        with self.connection() as db:
            rows = db.execute(
                """SELECT channel,provider,status,count(*) AS count FROM jobs
                   WHERE workspace=? AND created>=? GROUP BY channel,provider,status""",
                (workspace, time.time() - 86400),
            )
            return [dict(row) for row in rows]

    @staticmethod
    def _history_filter(workspace, channel, recipient, status, provider, since, until, device=""):
        sql = " FROM jobs WHERE workspace=?"
        args = [workspace]
        if channel:
            sql += " AND channel=?"
            args.append(channel)
        if device:
            sql += " AND provider='handset' AND (target_device=? OR provider_ref=?)"
            args.extend([device, device])
        if recipient:
            sql += " AND instr(recipient, ?) > 0"
            args.append(recipient)
        if status:
            sql += " AND status=?"
            args.append(status)
        if provider:
            sql += " AND provider=?"
            args.append(provider)
        if since is not None:
            sql += " AND created>=?"
            args.append(since)
        if until is not None:
            sql += " AND created<=?"
            args.append(until)
        return sql, args

    def history(self, workspace, channel, limit, offset, recipient="", status="", provider="", since=None, until=None,
                device=""):
        sql, args = self._history_filter(workspace, channel, recipient, status, provider, since, until, device)
        with self.connection() as db:
            rows = db.execute(
                "SELECT *" + sql + " ORDER BY created DESC,id DESC LIMIT ? OFFSET ?", (*args, limit, offset)
            )
            return [{**self.public(row), "text": self.vault.open_or_empty(row["body"])} for row in rows]

    def history_total(self, workspace, channel, recipient="", status="", provider="", since=None, until=None, device=""):
        sql, args = self._history_filter(workspace, channel, recipient, status, provider, since, until, device)
        with self.connection() as db:
            return db.execute("SELECT count(*)" + sql, args).fetchone()[0]

    def unified_activity(self, workspace, device="", limit=20, offset=0,
                         channel="", status="", provider="", recipient="",
                         since=None, until=None):
        include_jobs = 0 if status == "received" else 1
        include_inbound = 1 if (
            channel in ("", "sms")
            and status in ("", "received")
            and provider in ("", "live", "handset", "android")
        ) else 0
        params = {
            "workspace": workspace,
            "device": device,
            "channel": channel,
            "status": status,
            "provider": provider,
            "recipient": recipient,
            "since": since,
            "until": until,
            "include_jobs": include_jobs,
            "include_inbound": include_inbound,
            "limit": limit,
            "offset": offset,
        }
        # Page references across both tables first. Message bodies are decrypted only for visible rows.
        with self.connection() as db:
            db.execute("BEGIN")
            total = db.execute(
                """SELECT
                    (CASE WHEN :include_jobs = 1 THEN (
                        SELECT count(*) FROM jobs
                        WHERE workspace=:workspace
                          AND (:channel='' OR channel=:channel)
                          AND (:device='' OR (provider='handset' AND (target_device=:device OR provider_ref=:device)))
                          AND (:recipient='' OR instr(recipient, :recipient) > 0)
                          AND (:status='' OR status=:status)
                          AND (:provider='' OR provider=:provider)
                          AND (:since IS NULL OR created>=:since)
                          AND (:until IS NULL OR created<=:until)
                    ) ELSE 0 END)
                    +
                    (CASE WHEN :include_inbound = 1 THEN (
                        SELECT count(*) FROM inbound i
                        WHERE i.workspace=:workspace
                          AND (:device='' OR i.device=:device)
                          AND (:recipient='' OR instr(i.sender, :recipient) > 0)
                          AND (:since IS NULL OR i.created>=:since)
                          AND (:until IS NULL OR i.created<=:until)
                          AND (
                            :provider NOT IN ('handset', 'android')
                            OR (:provider='handset' AND EXISTS (
                                SELECT 1 FROM handsets h WHERE h.workspace=i.workspace AND h.id=i.device
                            ))
                            OR (:provider='android' AND NOT EXISTS (
                                SELECT 1 FROM handsets h WHERE h.workspace=i.workspace AND h.id=i.device
                            ))
                          )
                    ) ELSE 0 END)""",
                params,
            ).fetchone()[0]
            rows = db.execute(
                """WITH page AS (
                    SELECT 'job' AS source, rowid AS position, created
                    FROM jobs
                    WHERE :include_jobs = 1
                      AND workspace=:workspace
                      AND (:channel='' OR channel=:channel)
                      AND (:device='' OR (provider='handset' AND (target_device=:device OR provider_ref=:device)))
                      AND (:recipient='' OR instr(recipient, :recipient) > 0)
                      AND (:status='' OR status=:status)
                      AND (:provider='' OR provider=:provider)
                      AND (:since IS NULL OR created>=:since)
                      AND (:until IS NULL OR created<=:until)
                    UNION ALL
                    SELECT 'sms' AS source, i.rowid AS position, i.created AS created
                    FROM inbound i
                    WHERE :include_inbound = 1
                      AND i.workspace=:workspace
                      AND (:device='' OR i.device=:device)
                      AND (:recipient='' OR instr(i.sender, :recipient) > 0)
                      AND (:since IS NULL OR i.created>=:since)
                      AND (:until IS NULL OR i.created<=:until)
                      AND (
                        :provider NOT IN ('handset', 'android')
                        OR (:provider='handset' AND EXISTS (
                            SELECT 1 FROM handsets h WHERE h.workspace=i.workspace AND h.id=i.device
                        ))
                        OR (:provider='android' AND NOT EXISTS (
                            SELECT 1 FROM handsets h WHERE h.workspace=i.workspace AND h.id=i.device
                        ))
                      )
                    ORDER BY created DESC, source, position DESC
                    LIMIT :limit OFFSET :offset
                )
                SELECT j.*, page.source, page.position, page.created AS activity_time,
                       i.sender, i.message, i.device, h.id AS handset_id
                FROM page
                LEFT JOIN jobs j ON page.source='job' AND j.rowid=page.position
                LEFT JOIN inbound i ON page.source='sms' AND i.rowid=page.position
                LEFT JOIN handsets h ON h.workspace=i.workspace AND h.id=i.device
                ORDER BY page.created DESC, page.source, page.position DESC""",
                params,
            )
            items = []
            for row in rows:
                if row["source"] == "job":
                    items.append({**self.public(row), "text": self.vault.open_or_empty(row["body"])})
                else:
                    items.append({"id": "inbound-sms-" + str(row["position"]), "kind": "inbound", "channel": "sms",
                                  "provider": "handset" if row["handset_id"] else "android", "recipient": row["sender"],
                                  "status": "received", "created": row["activity_time"], "phone": row["device"],
                                  "text": self.vault.open_or_empty(row["message"]), "connection_retries": 0})
            return {"items": items, "total": total}

    @staticmethod
    def _handset_filter(workspace, channel, device, recipient, status, since, until):
        sql = " FROM jobs WHERE workspace=? AND provider='handset'"
        args: list = [workspace]
        if channel:
            sql += " AND channel=?"
            args.append(channel)
        if device:
            sql += " AND (target_device=? OR provider_ref=?)"
            args.extend([device, device])
        if recipient:
            sql += " AND instr(recipient, ?) > 0"
            args.append(recipient)
        if status:
            sql += " AND status=?"
            args.append(status)
        if since is not None:
            sql += " AND created>=?"
            args.append(since)
        if until is not None:
            sql += " AND created<=?"
            args.append(until)
        return sql, args

    def handset_activity(self, workspace, limit, offset, channel="", device="", recipient="", status="",
                         since=None, until=None):
        sql, args = self._handset_filter(workspace, channel, device, recipient, status, since, until)
        with self.connection() as db:
            rows = db.execute(
                "SELECT *" + sql + " ORDER BY created DESC,id DESC LIMIT ? OFFSET ?", (*args, limit, offset)
            )
            return [{**self.public(row), "text": self.vault.open_or_empty(row["body"])} for row in rows]

    def handset_activity_total(self, workspace, channel="", device="", recipient="", status="", since=None, until=None):
        sql, args = self._handset_filter(workspace, channel, device, recipient, status, since, until)
        with self.connection() as db:
            return db.execute("SELECT count(*)" + sql, args).fetchone()[0]

    def inbound_handset(self, workspace, limit, offset=0, device="", sender="", since=None):
        device = device or None
        pattern = f"%{sender}%" if sender else None
        filters = (workspace, device, device, pattern, pattern, since, since)
        with self.connection() as db:
            db.execute("BEGIN")
            total = db.execute(
                """SELECT count(*) FROM inbound WHERE workspace=?
                   AND (? IS NULL OR device=?) AND (? IS NULL OR sender LIKE ?)
                   AND (? IS NULL OR created>=?)""",
                filters,
            ).fetchone()[0]
            rows = db.execute(
                """SELECT inbound.event AS event,inbound.sender AS sender,inbound.message AS message,
                          inbound.received_at AS received_at,inbound.device AS device,
                          COALESCE(handsets.name,'') AS phone,inbound.created AS created
                   FROM inbound LEFT JOIN handsets
                     ON handsets.id=inbound.device AND handsets.workspace=inbound.workspace
                   WHERE inbound.workspace=? AND (? IS NULL OR inbound.device=?)
                     AND (? IS NULL OR inbound.sender LIKE ?) AND (? IS NULL OR inbound.created>=?)
                   ORDER BY inbound.created DESC,inbound.event DESC LIMIT ? OFFSET ?""",
                (*filters, limit, offset),
            )
            return [{**dict(row), "message": self.vault.open(row["message"])} for row in rows], total

    def timeline(self, workspace, channel, job_id):
        with self.connection() as db:
            db.execute("BEGIN")
            job = db.execute(
                "SELECT * FROM jobs WHERE workspace=? AND channel=? AND id=?", (workspace, channel, job_id)
            ).fetchone()
            if not job:
                raise Problem(404, "Activity not found")
            events = db.execute("SELECT id,status,detail,created FROM events WHERE job_id=? ORDER BY id", (job_id,))
            return {**self.public(job), "text": self.vault.open(job["body"]),
                    "can_end": False, "events": [dict(event) for event in events]}

    def cancel(self, workspace, channel, job_id):
        self.get(job_id, workspace, channel)
        with self.connection(True) as db:
            if not self._transition(db, job_id, "cancelled", "Cancelled by API"):
                raise Problem(409, "Only queued requests can be cancelled")

    def _queue_inbound_webhook(self, db, workspace, provider, device, event_id, sender, message, received_at, created, channel="sms"):
        if not self._webhook_target(db, workspace, device):
            return
        body = json.dumps({
            "type": "message.received",
            "delivery_id": f"inbound:{workspace}:{device}:{event_id}",
            "workspace": workspace,
            "device": device,
            "channel": channel,
            "provider": provider,
            "sender": sender,
            "message": message[:4000],
            "received_at": received_at,
            "created": created,
        }, separators=(",", ":"))
        db.execute(
            "INSERT INTO webhook_outbox(workspace,body,due,status) VALUES (?,?,?,'pending')",
            (workspace, self.vault.seal(body), created),
        )
        db.webhook_ready = True

    def receive_handset_inbound(self, db, workspace, device_id, event_id, sender, message, received_at):
        """Store a handset event in the caller's authenticated write transaction."""
        now = time.time()
        result = db.execute(
            "INSERT OR IGNORE INTO inbound VALUES (?,?,?,?,?,?,?)",
            (workspace, device_id, event_id, sender, self.vault.seal(message), received_at or "", now),
        )
        if not result.rowcount:
            return False
        self._queue_inbound_webhook(
            db, workspace, "handset", device_id, event_id, sender, message, received_at or "", now,
        )
        return True

    def receive_sms(self, workspace, event):
        payload = event.payload
        with self.connection(True) as db:
            if event.event == "sms:received":
                now = time.time()
                result = db.execute(
                    "INSERT OR IGNORE INTO inbound VALUES (?,?,?,?,?,?,?)",
                    (workspace, event.deviceId, event.id, payload.sender or "",
                     self.vault.seal(payload.message or ""), payload.receivedAt or "", now),
                )
                if result.rowcount:
                    self._queue_inbound_webhook(
                        db, workspace, "android", event.deviceId, event.id,
                        payload.sender or "", payload.message or "", payload.receivedAt or "", now,
                    )
                return
            status = {"sms:sent": "sent", "sms:delivered": "delivered", "sms:failed": "failed"}[event.event]
            row = db.execute(
                """SELECT id,recipient FROM jobs WHERE workspace=? AND provider='android'
                   AND (id=? OR provider_ref=?) LIMIT 1""", (workspace, payload.messageId, payload.messageId)
            ).fetchone()
            if row and (not payload.recipient or row["recipient"] == payload.recipient):
                self._transition(db, row["id"], status, "Signed Android gateway event")

    def inbound(self, workspace, limit):
        with self.connection() as db:
            return [{**row, "message": self.vault.open(row["message"])} for row in (
                dict(r) for r in db.execute(
                    """SELECT inbound.event AS event,inbound.sender AS sender,inbound.message AS message,
                              inbound.received_at AS received_at, COALESCE(handsets.name,'') AS phone
                       FROM inbound LEFT JOIN handsets
                         ON handsets.id=inbound.device AND handsets.workspace=inbound.workspace
                       WHERE inbound.workspace=? ORDER BY inbound.created DESC LIMIT ?""", (workspace, limit)))]

    def server_secret(self, name):
        """A random secret generated once and kept (sealed when HTTPPHONE_DATA_KEY is set) in the database."""
        with self.connection(True) as db:
            db.execute("INSERT OR IGNORE INTO server_secrets VALUES (?,?)", (name, self.vault.seal(secrets.token_hex(32))))
            return bytes.fromhex(self.vault.open(db.execute("SELECT value FROM server_secrets WHERE name=?", (name,)).fetchone()[0]))

    def web_invitation(self, job, text):
        """Queue the SMS that carries a web call's join link through the paired phone. Once per call."""
        now = time.time()
        idem = f"web-invite:{job['id']}"
        with self.connection(True) as db:
            if db.execute("SELECT 1 FROM jobs WHERE workspace=? AND idem=?", (job["workspace"], idem)).fetchone():
                return
            payload = {"provider": "handset", "recipient": job["recipient"], "text": text,
                       "ttl": max(30, int(job["expires"] - now))}
            self.insert_job(db, job["workspace"], "sms", payload, idem, digest(idem), now)

    def web_call_join(self, job_id):
        """Claim the one allowed join of a web call. True only for the first caller while the call is still ringing."""
        with self.connection(True) as db:
            row = db.execute("SELECT status,expires FROM jobs WHERE id=? AND provider='web'", (job_id,)).fetchone()
            if not row or row["status"] != "ringing":
                return False
            if row["expires"] <= time.time():  # report the expiry now rather than at the next sweep
                self._transition(db, job_id, "failed", "Nobody joined before the call link expired")
                return False
            return self._transition(db, job_id, "answered", "Caller joined in the browser")

    def sweep_web_calls(self, live_ids, grace_seconds=30):
        """Close web calls nobody joined in time, and calls whose session died with a previous process."""
        now = time.time()
        abandoned = now - grace_seconds
        with self.connection() as db:
            due = db.execute(
                """SELECT 1 FROM jobs WHERE provider='web' AND status='ringing' AND expires<=? LIMIT 1""",
                (now,),
            ).fetchone()
            if not due:
                candidates = db.execute(
                    """SELECT id FROM jobs WHERE provider='web' AND status='answered' AND updated<? LIMIT 100""",
                    (abandoned,),
                )
                if not any(row["id"] not in live_ids for row in candidates):
                    return
        with self.connection(True) as db:
            for row in db.execute("SELECT id FROM jobs WHERE provider='web' AND status='ringing' AND expires<=? LIMIT 100", (now,)).fetchall():
                self._transition(db, row["id"], "failed", "Nobody joined before the call link expired")
            for row in db.execute(
                "SELECT id FROM jobs WHERE provider='web' AND status='answered' AND updated<? LIMIT 100", (now - grace_seconds,)
            ).fetchall():
                if row["id"] not in live_ids:
                    self._transition(db, row["id"], "failed", "Call interrupted: the gateway restarted or the connection was lost")

    def bluetooth_candidates(self, workspace):
        now = time.time()
        with self.connection() as db:
            return [dict(row) for row in db.execute(
                """SELECT id,workspace,status,expires,updated FROM jobs WHERE provider='bluetooth' AND workspace=?
                   AND status IN ('dispatching','provider_accepted','ringing','answered','unknown')
                   AND created>? AND (updated<? OR created>?)
                   AND (status!='dispatching' OR updated<?)
                   ORDER BY updated LIMIT 4""", (workspace, now - 1200, now - 5, now - 690, now - 7),
            )]

    def interrupted_sim_calls(self, workspace):
        with self.connection() as db:
            return [row["id"] for row in db.execute(
                """SELECT id FROM jobs WHERE provider='sim_sip' AND workspace=?
                   AND status IN ('dispatching','provider_accepted','ringing','answered','unknown')""", (workspace,),
            )]

    def reconcile_candidates(self):
        with self.connection() as db:
            return [self.readable(row) for row in db.execute(
                """SELECT * FROM jobs WHERE provider='android' AND status IN ('provider_accepted','sent','unknown')
                   AND created>? ORDER BY updated LIMIT 10""", (time.time() - 86400,)
            )]

    def touch(self, job_id):
        with self.connection(True) as db:
            db.execute("UPDATE jobs SET updated=? WHERE id=?", (time.time(), job_id))

    def next_dispatch_due(self, channel):
        with self.connection() as db:
            return db.execute(
                "SELECT MIN(not_before) FROM jobs WHERE channel=? AND status='queued' AND provider!='handset'",
                (channel,),
            ).fetchone()[0]

    def next_webhook_due(self):
        with self.connection() as db:
            return db.execute(
                """SELECT MIN(soonest) FROM (
                    SELECT MIN(due) AS soonest FROM deliveries WHERE status='pending'
                    UNION ALL
                    SELECT MIN(due) FROM webhook_outbox WHERE status='pending'
                )"""
            ).fetchone()[0]

    def webhooks_due(self):
        """Check both queues without opening a write transaction or reading payloads."""
        now = time.time()
        with self.connection() as db:
            return bool(db.execute(
                """SELECT EXISTS(SELECT 1 FROM deliveries WHERE status='pending' AND due<=?)
                       OR EXISTS(SELECT 1 FROM webhook_outbox WHERE status='pending' AND due<=?)""",
                (now, now),
            ).fetchone()[0])

    def next_delivery(self):
        with self.connection(True) as db:
            row = db.execute(
                """SELECT d.event_id,d.attempt,e.job_id,e.status,e.created,j.channel,j.provider,j.workspace,
                          j.target_device,j.provider_ref
                   FROM deliveries d JOIN events e ON e.id=d.event_id JOIN jobs j ON j.id=e.job_id
                   WHERE d.status='pending' AND d.due<=? ORDER BY d.due,d.event_id LIMIT 1""",
                (time.time(),),
            ).fetchone()
            if not row:
                return None
            target = self._webhook_target(db, row["workspace"], self._job_webhook_device(row))
            if not target:
                db.execute(
                    "UPDATE deliveries SET status='failed',attempt=?,due=? WHERE event_id=?",
                    (row["attempt"] + 1, time.time(), row["event_id"]),
                )
                return None
            result = dict(row)
            result["webhook_url"], result["webhook_secret"] = target
            return result

    def finish_delivery(self, event_id, attempt, success):
        with self.connection(True) as db:
            db.execute("UPDATE deliveries SET status=?,attempt=?,due=? WHERE event_id=?",
                       ("sent" if success else "failed" if attempt >= 6 else "pending",
                        attempt, time.time() + WEBHOOK_RETRY_BASE_SECONDS * 3 ** attempt, event_id))

    def next_outbox(self):
        with self.connection(True) as db:
            row = db.execute(
                """SELECT id,workspace,body,attempt FROM webhook_outbox
                   WHERE status='pending' AND due<=? ORDER BY due,id LIMIT 1""",
                (time.time(),),
            ).fetchone()
            if not row:
                return None
            result = dict(row)
            result["body"] = self.vault.open(result["body"])
            device = self._outbox_device(json.loads(result["body"]))
            target = self._webhook_target(db, row["workspace"], device)
            if not target:
                db.execute(
                    "UPDATE webhook_outbox SET status='failed',attempt=?,due=? WHERE id=?",
                    (row["attempt"] + 1, time.time(), row["id"]),
                )
                return None
            result["webhook_url"], result["webhook_secret"] = target
            return result

    def finish_outbox(self, outbox_id, attempt, success):
        with self.connection(True) as db:
            db.execute(
                "UPDATE webhook_outbox SET status=?,attempt=?,due=? WHERE id=?",
                ("sent" if success else "failed" if attempt >= 6 else "pending",
                 attempt, time.time() + WEBHOOK_RETRY_BASE_SECONDS * 3 ** attempt, outbox_id),
            )

    def prune(self):
        now = time.time()
        with self.connection(True) as db:
            db.execute("DELETE FROM whatsapp_receipts WHERE created<?", (now - 86400,))
            db.execute("UPDATE jobs SET media_url='' WHERE provider NOT IN ('meta','openwa') AND media_url!='' AND (created<? OR status IN ('failed','completed','expired','cancelled'))",
                       (now - 3600,))
            db.execute("UPDATE jobs SET body='',media_url='' WHERE created<? AND status NOT IN ('queued','dispatching')",
                       (now - self.settings.message_text_days * 86400,))
            db.execute("DELETE FROM jobs WHERE created<?", (now - self.settings.retention_days * 86400,))
            db.execute("DELETE FROM inbound WHERE created<?", (now - 7 * 86400,))
            db.execute("DELETE FROM webhook_outbox WHERE status!='pending' AND due<?", (now - 7 * 86400,))
            db.execute("DELETE FROM campaigns WHERE created<? AND state!='draft'",
                       (now - self.settings.retention_days * 86400,))
            if self.settings.consent_retention_days:
                cutoff = now - self.settings.consent_retention_days * 86400
                db.execute("DELETE FROM consents WHERE updated<?", (cutoff,))
                db.execute("DELETE FROM marketing WHERE updated<?", (cutoff,))
            db.execute("DELETE FROM audit_log WHERE ts<?", (now - AUDIT_RETENTION_DAYS * 86400,))
            db.execute("DELETE FROM otp_challenges WHERE expires<?", (now - 86400,))
            from .accounts import SESSION_IDLE_SECONDS
            db.execute("DELETE FROM sessions WHERE expires<? OR last_seen<?", (now, now - SESSION_IDLE_SECONDS))

    def erase_recipient(self, workspace, number, by=None):
        """Delete everything held about one phone number in this workspace (a data-subject erasure request).

        Removes its jobs (and their events, queued webhook deliveries and OTP challenges), received messages,
        consent and marketing records, queued webhook payloads that mention it, and takes it out of unlaunched
        campaign recipient lists. Returns what was removed. The audit log keeps only a masked number.
        """
        digits = number.lstrip("+")
        with self.connection(True) as db:
            jobs = db.execute("DELETE FROM jobs WHERE workspace=? AND recipient=?", (workspace, number)).rowcount
            inbound = db.execute(
                "DELETE FROM inbound WHERE workspace=? AND replace(replace(sender,'+',''),' ','')=?",
                (workspace, digits)).rowcount
            consents = db.execute("DELETE FROM consents WHERE workspace=? AND recipient=?", (workspace, number)).rowcount
            consents += db.execute("DELETE FROM marketing WHERE workspace=? AND recipient=?", (workspace, number)).rowcount
            webhooks = 0
            for row in db.execute(
                "SELECT id,body FROM webhook_outbox WHERE workspace=? AND body LIKE ?", (workspace, f"%{digits}%")
            ).fetchall():
                body = self.vault.open(row["body"])
                try:
                    payload = json.loads(body)
                except ValueError:
                    continue
                sender = str(payload.get("sender", "")).replace("+", "").replace(" ", "")
                if sender == digits:
                    webhooks += db.execute("DELETE FROM webhook_outbox WHERE id=?", (row["id"],)).rowcount
            campaigns = 0
            for row in db.execute(
                "SELECT id,recipients FROM campaigns WHERE workspace=? AND recipients LIKE ?",
                (workspace, f"%{number}%"),
            ).fetchall():
                try:
                    people = json.loads(row["recipients"])
                except ValueError:
                    continue
                kept = [person for person in people if person != number]
                if len(kept) != len(people):
                    db.execute("UPDATE campaigns SET recipients=? WHERE id=?", (json.dumps(kept), row["id"]))
                    campaigns += 1
            result = {"jobs": jobs, "messages": inbound, "consents": consents,
                      "queued_webhooks": webhooks, "campaigns": campaigns}
            self.audit(db, workspace, by, "recipient.erase", self.mask(number),
                       " ".join(f"{name}={count}" for name, count in result.items()))
        return result
