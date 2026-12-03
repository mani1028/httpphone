"""OTP, explicit marketing permission, and campaign persistence."""

import hmac
import json
import math
import secrets
import time
import uuid

from .config import digest
from .store import Problem

OTP_TTL = 300
OTP_ATTEMPTS = 5
CAMPAIGN_CAP = 100


def initialize(db):
    columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
    for column, definition in {
        "invite": "INTEGER NOT NULL DEFAULT 0",
        "kind": "TEXT NOT NULL DEFAULT 'service'",
        "campaign_id": "TEXT NOT NULL DEFAULT ''",
        "not_before": "REAL NOT NULL DEFAULT 0",
        "connection_retries": "INTEGER NOT NULL DEFAULT 0",
    }.items():
        if column not in columns:
            db.execute(f"ALTER TABLE jobs ADD COLUMN {column} {definition}")
    db.executescript("""
        CREATE INDEX IF NOT EXISTS jobs_campaign ON jobs(workspace,campaign_id);
        CREATE TABLE IF NOT EXISTS otp_challenges (
            id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
            workspace TEXT NOT NULL, recipient TEXT NOT NULL, purpose TEXT NOT NULL,
            created REAL NOT NULL, expires REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
            state TEXT NOT NULL DEFAULT 'pending'
        );
        CREATE INDEX IF NOT EXISTS otp_recipient ON otp_challenges(workspace,recipient,created);
        CREATE TABLE IF NOT EXISTS marketing (
            workspace TEXT NOT NULL, recipient TEXT NOT NULL, channel TEXT NOT NULL,
            allowed INTEGER NOT NULL, evidence TEXT NOT NULL, updated REAL NOT NULL,
            PRIMARY KEY (workspace,recipient,channel)
        );
        CREATE TABLE IF NOT EXISTS campaigns (
            id TEXT PRIMARY KEY, workspace TEXT NOT NULL, name TEXT NOT NULL,
            channel TEXT NOT NULL, provider TEXT NOT NULL, text TEXT NOT NULL,
            recipients TEXT NOT NULL, state TEXT NOT NULL, created REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS campaigns_workspace ON campaigns(workspace,created DESC);
    """)


def otp_code(settings, job_id, provider):
    if provider == "simulator":
        return "123456"
    # Only this per-challenge derivation is used for both send and verify. No code is stored.
    tag = hmac.digest(settings.otp_secret.encode(), f"httpphone:otp:{job_id}".encode(), "sha256")
    return f"{int.from_bytes(tag[:8], 'big') % 1_000_000:06d}"


def otp_create(store, workspace, data, idem):
    now = time.time()
    fingerprint = digest(json.dumps(["otp", data], sort_keys=True))
    with store.connection(True) as db:
        previous = db.execute(
            "SELECT id,fingerprint,kind FROM jobs WHERE workspace=? AND idem=?", (workspace, idem)
        ).fetchone()
        if previous:
            if previous["fingerprint"] != fingerprint or previous["kind"] != "otp":
                raise Problem(409, "Idempotency key already used for another request")
            return otp_public(db, workspace, previous["id"])
        paused = store.preferences(workspace, db)
        channel = "whatsapp" if data["provider"] == "handset_whatsapp" else "sms"
        if not paused[channel]:
            raise Problem(409, f"{channel.title()} is paused")
        # The paired phone sends the code from its own WhatsApp; the job then looks like any other phone job.
        stored = {**data, "provider": "handset"} if data["provider"] == "handset_whatsapp" else data
        count, latest = db.execute(
            "SELECT count(*),max(created) FROM otp_challenges WHERE workspace=? AND recipient=? AND created>?",
            (workspace, data["recipient"], now - 3600),
        ).fetchone()
        limit = store.rate_limit(workspace, db)
        used, oldest = store.rate_usage(workspace, db, now)
        if used >= limit:
            wait = max(1, math.ceil((oldest or now) + 60 - now))
            raise Problem(429, f"OTP rate limit reached ({limit} per minute). Retry in {wait}s.",
                          {"Retry-After": str(wait)})
        if latest and now - latest < 45:
            wait = max(1, math.ceil(45 - (now - latest)))
            raise Problem(429, f"Wait {wait}s before requesting another code for this number.",
                          {"Retry-After": str(wait)})
        if count >= 5:
            raise Problem(429, "OTP rate limit reached for this number. Try again later.")
        job = store.insert_job(db, workspace, channel, {**stored, "ttl": OTP_TTL}, idem, fingerprint, now, kind="otp")
        db.execute(
            """UPDATE otp_challenges SET state='superseded'
               WHERE workspace=? AND recipient=? AND purpose=? AND state='pending'""",
            (workspace, data["recipient"], data["purpose"]),
        )
        db.execute(
            "INSERT INTO otp_challenges (id,workspace,recipient,purpose,created,expires) VALUES (?,?,?,?,?,?)",
            (job["id"], workspace, data["recipient"], data["purpose"], now, now + OTP_TTL),
        )
        return otp_public(db, workspace, job["id"])


def otp_public(db, workspace, challenge):
    row = db.execute(
        """SELECT o.id,o.expires,o.state,o.purpose,j.provider,j.status AS delivery_status
           FROM otp_challenges o JOIN jobs j ON j.id=o.id WHERE o.workspace=? AND o.id=?""",
        (workspace, challenge),
    ).fetchone()
    if not row:
        raise Problem(404, "OTP challenge not found")
    result = dict(row)
    if result["state"] == "pending" and result["expires"] <= time.time():
        result["state"] = "expired"
    return result


def otp_verify(store, workspace, challenge, code):
    with store.connection(True) as db:
        info = otp_public(db, workspace, challenge)
        if info["state"] != "pending":
            raise Problem(409, f"OTP challenge is {info['state']}")
        if info["delivery_status"] not in {"provider_accepted", "sent", "delivered"}:
            raise Problem(409, "OTP delivery is not ready")
        ok = secrets.compare_digest(otp_code(store.settings, challenge, info["provider"]), code)
        if ok:
            db.execute("UPDATE otp_challenges SET state='verified' WHERE id=?", (challenge,))
            recipient = db.execute("SELECT recipient FROM otp_challenges WHERE id=?", (challenge,)).fetchone()[0]
            if info["provider"] == "simulator":
                return {"verified": False, "simulation_passed": True}
            return {"verified": True, "recipient": recipient, "purpose": info["purpose"], "mode": "live"}
        db.execute("""UPDATE otp_challenges SET attempts=attempts+1,
                   state=CASE WHEN attempts+1>=? THEN 'locked' ELSE state END WHERE id=?""",
                   (OTP_ATTEMPTS, challenge))
        return {"verified": False}


def marketing_allowed(db, workspace, recipient, channel):
    row = db.execute("SELECT allowed FROM marketing WHERE workspace=? AND recipient=? AND channel=?",
                     (workspace, recipient, channel)).fetchone()
    return bool(row and row["allowed"])


def save_marketing(store, workspace, data, by=None):
    with store.connection(True) as db:
        store.audit(db, workspace, by, "marketing.allow" if data["allowed"] else "marketing.withdraw",
                    store.mask(data["recipient"]), data["channel"])
        db.execute(
            """INSERT INTO marketing VALUES (?,?,?,?,?,?)
               ON CONFLICT(workspace,recipient,channel) DO UPDATE SET allowed=excluded.allowed,
               evidence=excluded.evidence,updated=excluded.updated""",
            (workspace, data["recipient"], data["channel"], data["allowed"], data["evidence"], time.time()),
        )


def list_marketing(store, workspace, limit, offset):
    with store.connection() as db:
        return [dict(row) for row in db.execute(
            """SELECT recipient,channel,allowed,evidence,updated FROM marketing WHERE workspace=?
               ORDER BY updated DESC,recipient,channel LIMIT ? OFFSET ?""", (workspace, limit, offset)
        )]


def campaign_create(store, workspace, data):
    campaign_id = uuid.uuid4().hex
    with store.connection(True) as db:
        db.execute("INSERT INTO campaigns VALUES (?,?,?,?,?,?,?,'draft',?)",
                   (campaign_id, workspace, data["name"], data["channel"], data["provider"],
                    data["text"], json.dumps(list(dict.fromkeys(data["recipients"]))), time.time()))
        return campaign_view(db, workspace, campaign_id)


def campaign_row(db, workspace, campaign_id):
    row = db.execute("SELECT * FROM campaigns WHERE workspace=? AND id=?", (workspace, campaign_id)).fetchone()
    if not row:
        raise Problem(404, "Campaign not found")
    return row


def campaign_view(db, workspace, campaign_id):
    row = campaign_row(db, workspace, campaign_id)
    totals = {part["status"]: part["total"] for part in db.execute(
        "SELECT status,count(*) AS total FROM jobs WHERE workspace=? AND campaign_id=? GROUP BY status",
        (workspace, campaign_id),
    )}
    return {**dict(row), "recipients": json.loads(row["recipients"]), "totals": totals}


def campaign_list(store, workspace, limit, offset):
    with store.connection() as db:
        return [campaign_view(db, workspace, row["id"]) for row in db.execute(
            "SELECT id FROM campaigns WHERE workspace=? ORDER BY created DESC,id DESC LIMIT ? OFFSET ?",
            (workspace, limit, offset),
        )]


def campaign_launch(store, workspace, campaign_id):
    now = time.time()
    with store.connection(True) as db:
        row = campaign_row(db, workspace, campaign_id)
        if row["state"] == "launched":
            return campaign_view(db, workspace, campaign_id)
        if row["state"] != "draft" or not store.preferences(workspace, db)[row["channel"]]:
            raise Problem(409, "Campaign cannot launch in its current state")
        numbers = json.loads(row["recipients"])
        if any(not marketing_allowed(db, workspace, number, row["channel"]) for number in numbers):
            raise Problem(409, "Every recipient needs a current opt-in for this channel")
        pending, last = db.execute(
            "SELECT count(*),max(not_before) FROM jobs WHERE workspace=? AND kind='promotion' AND status='queued'",
            (workspace,),
        ).fetchone()
        if pending + len(numbers) > 2 * CAMPAIGN_CAP:
            raise Problem(429, "Campaign queue is full")
        spacing = 60 / store.rate_limit(workspace, db)
        start = max(now, (last or 0) + spacing)
        for index, number in enumerate(numbers):
            due = start + index * spacing
            idem = f"campaign:{campaign_id}:{index}"
            store.insert_job(db, workspace, row["channel"],
                             {"provider": row["provider"], "recipient": number, "text": row["text"],
                              "ttl": due - now + 600}, idem, digest(idem), now,
                             kind="promotion", campaign_id=campaign_id, not_before=due)
        db.execute("UPDATE campaigns SET state='launched' WHERE id=?", (campaign_id,))
        return campaign_view(db, workspace, campaign_id)


def campaign_cancel(store, workspace, campaign_id):
    with store.connection(True) as db:
        campaign_row(db, workspace, campaign_id)
        for row in db.execute(
            "SELECT id FROM jobs WHERE workspace=? AND campaign_id=? AND status='queued'",
            (workspace, campaign_id),
        ).fetchall():
            store._transition(db, row["id"], "cancelled", "Campaign stopped before dispatch")
        db.execute("UPDATE campaigns SET state='stopped' WHERE id=?", (campaign_id,))
        return campaign_view(db, workspace, campaign_id)
