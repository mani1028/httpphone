"""Scoped pairing and at-most-once handoff of SMS/voice jobs to an Android device."""

import secrets
import time
import uuid

from .config import digest
from .store import Actor, Problem

SCHEMA = """
CREATE TABLE IF NOT EXISTS handset_pairs (
    workspace TEXT PRIMARY KEY, code_hash TEXT NOT NULL UNIQUE, expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS handsets (
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL, last_seen REAL NOT NULL, paired REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS handsets_workspace ON handsets(workspace);
CREATE INDEX IF NOT EXISTS jobs_handset_queue ON jobs(workspace,provider,status,created);
"""

# A workspace can have several phones (one app install each). Up to this many per workspace.
MAX_PHONES = 10
# A phone is online after a recent authenticated pull. Leave room for network retries.
ONLINE_WINDOW_SECONDS = 35
HEARTBEAT_INTERVAL_SECONDS = 15


# Android lets an app that is not the default SMS app send about 30 SMS parts a minute before it asks the user.
# The phone follows the workspace limit but never paces itself above this ceiling.
SMS_PHONE_CEILING = 25

SMS_OUTCOMES = {"sent", "failed", "delivered"}
VOICE_OUTCOMES = {"ringing", "answered", "completed", "failed"}
# WhatsApp is sent by automating the WhatsApp app on the phone (testing only, see docs/WHATSAPP-PHONE.md). The phone
# can see that Send was pressed, not whether the message was delivered, so "sent" is the last outcome.
WHATSAPP_OUTCOMES = {"sent", "failed"}
CHANNELS = ("sms", "voice", "whatsapp")
LABELS = {"sms": "SMS", "voice": "call", "whatsapp": "WhatsApp message"}
FAILURE_REASONS = {
    "sms_limit": "Android blocked the SMS: the phone's sending limit was reached and the Allow prompt on the phone was not accepted",
    "radio_off": "Android could not send the SMS because the phone radio is off",
    "no_service": "Android could not send the SMS because the phone has no mobile service",
    "invalid_message": "Android rejected the SMS content or recipient",
    "generic_failure": "Android reported a send, dial, or delivery failure",
    "permission": "The phone is missing a permission (SMS or phone) needed for this job. Allow it in the HTTPPhone app on the phone",
    "sim_unavailable": "The selected SIM is not available on the phone. Check the SIM in the app",
    "delivery_failed": "The message left the phone but the carrier reported it was not delivered",
    "message_too_long": "The message is too long to send as one SMS on this phone",
    "dial_failed": "Android could not start the call",
    "whatsapp_missing": "WhatsApp is not installed on the phone",
    "whatsapp_access_off": "WhatsApp automation is not switched on for HTTPPhone on the phone (Accessibility settings)",
    "not_on_whatsapp": "WhatsApp reported that this number cannot receive messages",
    "whatsapp_timeout": "The phone could not send from the WhatsApp screen. Check that WhatsApp is signed in and opens without an app lock, then verify the recipient.",
    "whatsapp_unconfirmed": "WhatsApp did not confirm the send. The message may already be in the chat. Check WhatsApp on the sending phone before retrying.",
    "whatsapp_screen_locked": "The phone screen turned off or locked before sending. Turn on the screen and unlock the phone, then try again.",
}


def otp_text(settings, job_id):
    """The one-time code is derived from the job id on every use, so it is never stored; it is built only for the claim."""
    from .business import OTP_TTL, otp_code

    return (f"{otp_code(settings, job_id, 'handset')} is your HTTPPhone verification code. "
            f"It expires in {OTP_TTL // 60} minutes. Do not share it.")


def migrate(db):
    """Bring a database created before several phones per workspace up to the current shape.

    The old handsets table had UNIQUE(workspace), so it is rebuilt without it. The copy keeps every paired
    phone and its token hash. Safe to run on every start: it does nothing once the shape is current.
    """
    columns = {row["name"] for row in db.execute("PRAGMA table_info(handsets)")}
    if "paired" not in columns:
        db.execute("ALTER TABLE handsets ADD COLUMN paired REAL NOT NULL DEFAULT 0")
    for col in ("channel_sms", "channel_voice", "channel_whatsapp"):
        if col not in columns:
            db.execute(f"ALTER TABLE handsets ADD COLUMN {col} INTEGER NOT NULL DEFAULT 1")
    pair_columns = {row["name"] for row in db.execute("PRAGMA table_info(handset_pairs)")}
    if pair_columns:
        if "device_id" not in pair_columns:
            db.execute("ALTER TABLE handset_pairs ADD COLUMN device_id TEXT NOT NULL DEFAULT ''")
        if "replacement_for" not in pair_columns:
            db.execute("ALTER TABLE handset_pairs ADD COLUMN replacement_for TEXT NOT NULL DEFAULT ''")
        if "phone_label" not in pair_columns:
            db.execute("ALTER TABLE handset_pairs ADD COLUMN phone_label TEXT NOT NULL DEFAULT ''")
        for col in ("channel_sms", "channel_voice", "channel_whatsapp"):
            if col not in pair_columns:
                db.execute(f"ALTER TABLE handset_pairs ADD COLUMN {col} INTEGER NOT NULL DEFAULT 1")
        if "pending_webhook_url" not in pair_columns:
            db.execute("ALTER TABLE handset_pairs ADD COLUMN pending_webhook_url TEXT NOT NULL DEFAULT ''")
        if "pending_webhook_secret" not in pair_columns:
            db.execute("ALTER TABLE handset_pairs ADD COLUMN pending_webhook_secret TEXT NOT NULL DEFAULT ''")
    if "last_reconnect_id" not in columns:
        db.execute("ALTER TABLE handsets ADD COLUMN last_reconnect_id TEXT NOT NULL DEFAULT ''")
    if "bridge_cellular_ready" not in columns:
        db.execute("ALTER TABLE handsets ADD COLUMN bridge_cellular_ready INTEGER")
    if "bridge_detail" not in columns:
        db.execute("ALTER TABLE handsets ADD COLUMN bridge_detail TEXT NOT NULL DEFAULT ''")
    if "whatsapp_ready" not in columns:
        db.execute("ALTER TABLE handsets ADD COLUMN whatsapp_ready INTEGER")
    if "whatsapp_detail" not in columns:
        db.execute("ALTER TABLE handsets ADD COLUMN whatsapp_detail TEXT NOT NULL DEFAULT ''")
    if _unique_on_workspace(db):
        db.execute("""CREATE TABLE handsets_next (
            id TEXT PRIMARY KEY, workspace TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL, last_seen REAL NOT NULL, paired REAL NOT NULL DEFAULT 0,
            channel_sms INTEGER NOT NULL DEFAULT 1, channel_voice INTEGER NOT NULL DEFAULT 1,
            channel_whatsapp INTEGER NOT NULL DEFAULT 1, last_reconnect_id TEXT NOT NULL DEFAULT '',
            bridge_cellular_ready INTEGER, bridge_detail TEXT NOT NULL DEFAULT '',
            whatsapp_ready INTEGER, whatsapp_detail TEXT NOT NULL DEFAULT '')""")
        db.execute("""INSERT INTO handsets_next (
                id,workspace,token_hash,name,last_seen,paired,channel_sms,channel_voice,channel_whatsapp,
                last_reconnect_id,bridge_cellular_ready,bridge_detail,whatsapp_ready,whatsapp_detail)
            SELECT id,workspace,token_hash,name,last_seen,paired,
                   COALESCE(channel_sms,1), COALESCE(channel_voice,1), COALESCE(channel_whatsapp,1),last_reconnect_id,
                   bridge_cellular_ready, COALESCE(bridge_detail,''), whatsapp_ready, COALESCE(whatsapp_detail,'')
            FROM handsets""")
        db.execute("DROP TABLE handsets")
        db.execute("ALTER TABLE handsets_next RENAME TO handsets")
    db.execute("CREATE INDEX IF NOT EXISTS handsets_workspace ON handsets(workspace)")
    job_columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
    if "target_device" not in job_columns:
        db.execute("ALTER TABLE jobs ADD COLUMN target_device TEXT NOT NULL DEFAULT ''")


def _unique_on_workspace(db):
    for index in db.execute("PRAGMA index_list(handsets)"):
        columns = [row["name"] for row in db.execute("SELECT name FROM pragma_index_info(?)", (index["name"],))]
        if index["unique"] and columns == ["workspace"]:
            return True
    return False


def online_sms_count(db, workspace):
    return db.execute(
        "SELECT count(*) FROM handsets WHERE workspace=? AND channel_sms=1 AND last_seen>=?",
        (workspace, time.time() - ONLINE_WINDOW_SECONDS),
    ).fetchone()[0]


def _channels_row(row, prefs):
    return {
        "sms": bool(row["channel_sms"]) and prefs["sms"],
        "voice": bool(row["channel_voice"]) and prefs["voice"],
        "whatsapp": bool(row["channel_whatsapp"]) and prefs["whatsapp"],
    }


def enabled_channel_list(db, store, workspace, device_id):
    row = db.execute(
        "SELECT channel_sms, channel_voice, channel_whatsapp FROM handsets WHERE id=? AND workspace=?",
        (device_id, workspace),
    ).fetchone()
    if not row:
        return []
    flags = _channels_row(row, store.preferences(workspace, db))
    return [name for name in CHANNELS if flags[name]]


def device_allows_channel(store, workspace, device_id, channel):
    if channel not in CHANNELS:
        return False
    with store.connection() as db:
        return channel in enabled_channel_list(db, store, workspace, device_id)


def set_device_channels(store, workspace, device_id, sms, voice, whatsapp, by=None):
    with store.connection(True) as db:
        if not phone_exists_in(db, workspace, device_id):
            raise Problem(404, "Phone not found")
        prefs = store.preferences(workspace, db)
        if sms and not prefs["sms"]:
            raise Problem(422, "SMS is off for this workspace")
        if voice and not prefs["voice"]:
            raise Problem(422, "Voice is off for this workspace")
        if whatsapp and not prefs["whatsapp"]:
            raise Problem(422, "WhatsApp is off for this workspace")
        db.execute(
            """UPDATE handsets SET channel_sms=?, channel_voice=?, channel_whatsapp=?
               WHERE workspace=? AND id=?""",
            (int(sms), int(voice), int(whatsapp), workspace, device_id),
        )
        store.audit(
            db, workspace, by, "phone.channels",
            f"{device_id} sms={int(sms)} voice={int(voice)} whatsapp={int(whatsapp)}",
        )
    return phone_detail(store, workspace, device_id)


def phone_sms_per_minute(store, workspace):
    """The workspace SMS limit is shared by the SMS-enabled phones online now; each phone paces itself to its share.

    Each phone also stays under SMS_PHONE_CEILING, the most an unprompted Android app may send per minute.
    """
    with store.connection() as db:
        return _sms_share(db, workspace, store.rate_limit(workspace, db))


def _sms_share(db, workspace, limit):
    share = limit // max(1, online_sms_count(db, workspace))
    return max(1, min(share, SMS_PHONE_CEILING))


def status(store, workspace):
    cutoff = time.time() - ONLINE_WINDOW_SECONDS
    with store.connection() as db:
        rows = db.execute(
            """SELECT id,name,last_seen,paired,channel_sms,channel_voice,channel_whatsapp,last_reconnect_id,
                      bridge_cellular_ready,bridge_detail,whatsapp_ready,whatsapp_detail
               FROM handsets WHERE workspace=? ORDER BY paired,id""", (workspace,)
        ).fetchall()
    phones = []
    for row in rows:
        phone = {
            "id": row["id"], "name": row["name"], "online": row["last_seen"] >= cutoff, "paired_at": row["paired"],
            "last_seen": row["last_seen"], "last_reconnect_id": row["last_reconnect_id"],
            "channels": {name: bool(row[f"channel_{name}"]) for name in CHANNELS},
        }
        if row["channel_voice"] and row["bridge_cellular_ready"] is not None:
            phone["bridge_cellular_ready"] = bool(row["bridge_cellular_ready"])
            phone["bridge_detail"] = row["bridge_detail"] or ""
        if row["channel_whatsapp"]:
            if row["whatsapp_ready"] is not None:
                phone["whatsapp_ready"] = bool(row["whatsapp_ready"])
            detail = (row["whatsapp_detail"] or "").strip()
            if detail:
                phone["whatsapp_detail"] = detail
        phones.append(phone)
    return {
        "paired": bool(phones),
        "online": any(phone["online"] for phone in phones),
        "name": phones[0]["name"] if phones else "",
        "phones": phones,
        "max_phones": MAX_PHONES,
    }


def roster(store, token):
    """The phone's effective services and a minimal workspace roster from one read snapshot."""
    cutoff = time.time() - ONLINE_WINDOW_SECONDS
    with store.connection() as db:
        db.execute("BEGIN")
        device = auth(store, db, token)
        workspace = device["workspace"]
        enabled = enabled_channel_list(db, store, workspace, device["id"])
        rows = db.execute(
            "SELECT id,name,last_seen FROM handsets WHERE workspace=? ORDER BY paired,id", (workspace,),
        ).fetchall()
        share = _sms_share(db, workspace, store.rate_limit(workspace, db))
    return {
        "phones": [{"name": row["name"], "online": row["last_seen"] >= cutoff, "this": row["id"] == device["id"]}
                   for row in rows],
        "max_phones": MAX_PHONES,
        "sms_per_minute": share,
        "channels": {name: name in enabled for name in CHANNELS},
        "enabled_channels": enabled,
    }

def phone_exists(store, workspace, device_id):
    with store.connection() as db:
        return phone_exists_in(db, workspace, device_id)


def phone_row(store, workspace, device_id):
    with store.connection() as db:
        row = db.execute(
            "SELECT id,name,last_seen,paired FROM handsets WHERE workspace=? AND id=?",
            (workspace, device_id),
        ).fetchone()
    if not row:
        raise Problem(404, "Phone not found")
    cutoff = time.time() - ONLINE_WINDOW_SECONDS
    return {
        "id": row["id"],
        "name": row["name"],
        "online": row["last_seen"] >= cutoff,
        "paired_at": row["paired"],
    }


def phone_detail(store, workspace, device_id):
    """Counts, bound keys and webhook state for one paired phone."""
    phone = phone_row(store, workspace, device_id)
    since = time.time() - 86400
    with store.connection() as db:
        activity = db.execute(
            """SELECT channel,status,count(*) AS count FROM jobs
               WHERE workspace=? AND provider='handset'
                 AND (target_device=? OR provider_ref=?)
                 AND created>=?
               GROUP BY channel,status""",
            (workspace, device_id, device_id, since),
        ).fetchall()
        keys = db.execute(
            "SELECT id,name,scope FROM keys WHERE workspace=? AND device=?", (workspace, device_id),
        ).fetchall()
        hook = db.execute(
            "SELECT url,enabled FROM device_webhooks WHERE workspace=? AND device=?",
            (workspace, device_id),
        ).fetchone()
        channel_row = db.execute(
            "SELECT channel_sms, channel_voice, channel_whatsapp FROM handsets WHERE id=? AND workspace=?",
            (device_id, workspace),
        ).fetchone()
        prefs = store.preferences(workspace, db)
    return {
        **phone,
        "sms_per_minute": phone_sms_per_minute(store, workspace),
        "activity_24h": [dict(row) for row in activity],
        "api_keys": [dict(row) for row in keys],
        "channels": _channels_row(channel_row, prefs),
        "webhook": {
            "configured": bool(hook),
            "url": hook["url"] if hook else "",
            "enabled": bool(hook["enabled"]) if hook else False,
        },
    }


# Pairing codes are eight digits and live ten minutes. Guessing is bounded by the throttle in main.py; the length
# is the second line of defence. The gateway still accepts the six-digit codes issued before this change.
CODE_DIGITS = 8
CODE_TTL = 600


def create_pair(store, workspace, by=None, sms=None, voice=None, whatsapp=None,
                webhook_url="", webhook_secret=None, phone_label="", replacement_for=""):
    prefs = store.preferences(workspace)
    sms = prefs["sms"] if sms is None else sms
    voice = prefs["voice"] if voice is None else voice
    whatsapp = prefs["whatsapp"] if whatsapp is None else whatsapp
    if not replacement_for and not (sms or voice or whatsapp):
        raise Problem(422, "Enable at least one channel for the new phone")
    pending_url = ""
    pending_secret = None
    if webhook_url.strip():
        from .config import address
        target = address(webhook_url.strip(), {"https"})
        if not target:
            raise Problem(422, "Webhook URL must be HTTPS")
        if not webhook_secret or len(webhook_secret) < 32:
            raise Problem(422, "Webhook secret must be at least 32 characters when a URL is set")
        pending_url = target
        pending_secret = store.vault.seal(webhook_secret)
    expires = time.time() + CODE_TTL
    device_id = uuid.uuid4().hex
    with store.connection(True) as db:
        if replacement_for and not phone_exists_in(db, workspace, replacement_for):
            raise Problem(404, "Phone not found in this workspace")
        db.execute("DELETE FROM handset_pairs WHERE expires<=?", (time.time(),))
        for _ in range(12):
            code = f"{secrets.randbelow(10 ** CODE_DIGITS):0{CODE_DIGITS}d}"
            taken = db.execute(
                "SELECT 1 FROM handset_pairs WHERE code_hash=?",
                (digest(code),),
            ).fetchone()
            if taken:
                continue
            db.execute(
                """INSERT OR REPLACE INTO handset_pairs
                   (workspace,code_hash,expires,channel_sms,channel_voice,channel_whatsapp,
                    pending_webhook_url,pending_webhook_secret,device_id,phone_label,replacement_for)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (workspace, digest(code), expires, int(sms), int(voice), int(whatsapp),
                 pending_url, pending_secret or "", device_id, phone_label.strip(), replacement_for),
            )
            if replacement_for:
                store.audit(db, workspace, by, "phone.reconnect_code", replacement_for)
            else:
                store.audit(db, workspace, by, "phone.pairing_code")
            return {
                "code": code, "expires": expires, "device_id": device_id,
                "channels": {"sms": sms, "voice": voice, "whatsapp": whatsapp},
                "webhook_pending": bool(pending_url),
            }
    raise Problem(503, "Could not allocate a pairing code; retry")


def accept_pair(store, code, name, address="", channels=None):
    with store.connection(True) as db:
        pair = db.execute(
            """SELECT workspace, channel_sms, channel_voice, channel_whatsapp,
                      pending_webhook_url, pending_webhook_secret, device_id, phone_label, replacement_for
               FROM handset_pairs WHERE code_hash=? AND expires>?""",
            (digest(code), time.time()),
        ).fetchone()
        if not pair or not store.workspace_active(db, pair["workspace"]):
            raise Problem(401, "Pairing code is invalid or expired")
        workspace = pair["workspace"]
        token = secrets.token_urlsafe(32)
        device = pair["replacement_for"]
        if device:
            phone = db.execute("SELECT name FROM handsets WHERE workspace=? AND id=?", (workspace, device)).fetchone()
            if not phone:
                raise Problem(409, "This phone was removed. Create a new pairing code from Phones.")
            name = phone["name"]
            db.execute(
                "UPDATE handsets SET token_hash=?, last_seen=0, last_reconnect_id=? WHERE workspace=? AND id=?",
                (digest(token), pair["device_id"], workspace, device),
            )
            action = "phone.reconnected"
        else:
            count = db.execute("SELECT count(*) FROM handsets WHERE workspace=?", (workspace,)).fetchone()[0]
            if count >= MAX_PHONES:
                raise Problem(409, f"This workspace already has {MAX_PHONES} phones. Remove one in Phone before adding another.")
            device = pair["device_id"] or uuid.uuid4().hex
            name = pair["phone_label"] or name
            if channels is None:
                # Older clients and 'Use portal settings' keep the code's original preset.
                flags = tuple(bool(pair[f"channel_{channel}"]) for channel in CHANNELS)
            else:
                # A handset can narrow an admin's code, never extend it or turn on a paused workspace service.
                allowed = _channels_row(pair, store.preferences(workspace, db))
                flags = tuple(allowed[channel] and channel in channels for channel in CHANNELS)
                if not any(flags):
                    raise Problem(422, "None of the selected services are allowed for this phone. Choose another service or use portal settings.")
            db.execute(
                """INSERT INTO handsets
                   (id,workspace,token_hash,name,last_seen,paired,channel_sms,channel_voice,channel_whatsapp)
                   VALUES (?,?,?,?,0,?,?,?,?)""",
                (device, workspace, digest(token), name, time.time(), *flags),
            )
            if pair["pending_webhook_url"] and pair["pending_webhook_secret"]:
                db.execute(
                    "INSERT OR REPLACE INTO device_webhooks VALUES (?,?,?,?,?)",
                    (workspace, device, pair["pending_webhook_url"], pair["pending_webhook_secret"], 1),
                )
            action = "phone.paired"
        db.execute("DELETE FROM handset_pairs WHERE workspace=?", (workspace,))
        store.audit(db, workspace, Actor(f"phone:{device}", address), action, name)
        enabled = enabled_channel_list(db, store, workspace, device)
        return {"token": token, "workspace": workspace, "enabled_channels": enabled, "name": name}


def cancel_pair(store, workspace, device_id, actor):
    with store.connection(True) as db:
        removed = db.execute("DELETE FROM handset_pairs WHERE workspace=? AND device_id=?", (workspace, device_id))
        if removed.rowcount:
            store.audit(db, workspace, actor, "phone.pairing_cancelled", device_id)


def unlink(store, workspace, by=None):
    """Remove every phone in the workspace (the portal's "Remove all phones")."""
    with store.connection(True) as db:
        db.execute("DELETE FROM handset_pairs WHERE workspace=?", (workspace,))
        device_ids = [row["id"] for row in db.execute("SELECT id FROM handsets WHERE workspace=?", (workspace,))]
        for device_id in device_ids:
            revoke_phone(store, db, workspace, device_id, by)
        store.audit(db, workspace, by, "phone.unlink", "all phones")


def remove_phone(store, workspace, device_id, by=None):
    with store.connection(True) as db:
        if not phone_exists_in(db, workspace, device_id):
            raise Problem(404, "Phone not found in this workspace")
        revoke_phone(store, db, workspace, device_id, by)
        store.audit(db, workspace, by, "phone.unlink", device_id)


def unpair_self(store, token, address=""):
    """The phone removes itself when its owner resets pairing in the app."""
    with store.connection(True) as db:
        device = auth(store, db, token)
        workspace = device["workspace"]
        actor = Actor(f"phone:{device['id']}", address)
        revoke_phone(store, db, workspace, device["id"], actor)
        store.audit(db, workspace, actor, "phone.unlink", "removed by the phone")


def phone_exists_in(db, workspace, device_id):
    return bool(db.execute("SELECT 1 FROM handsets WHERE id=? AND workspace=?", (device_id, workspace)).fetchone())


def revoke_phone(store, db, workspace, device_id, by):
    """Remove one phone and end the jobs that can no longer be finished.

    The phone's own active jobs end. Queued jobs pinned to it end. Unpinned queued jobs stay for the other phones,
    unless this was the last phone: then nothing is left to claim them, so they end too.
    """
    db.execute("DELETE FROM handset_pairs WHERE workspace=? AND replacement_for=?", (workspace, device_id))
    db.execute("DELETE FROM handsets WHERE id=? AND workspace=?", (device_id, workspace))
    db.execute("DELETE FROM device_webhooks WHERE workspace=? AND device=?", (workspace, device_id))
    # Removing a phone must not widen its credentials to the entire workspace.
    revoked = db.execute(
        "SELECT id FROM keys WHERE workspace=? AND device=?", (workspace, device_id)
    ).fetchall()
    db.execute("DELETE FROM keys WHERE workspace=? AND device=?", (workspace, device_id))
    for row in revoked:
        store.audit(db, workspace, by, "key.revoke", row["id"], "Bound phone removed")
    active = db.execute(
        """SELECT id FROM jobs WHERE workspace=? AND provider='handset' AND status='dispatching' AND provider_ref=?""",
        (workspace, device_id),
    ).fetchall()
    for row in active:
        store._transition(db, row["id"], "cancelled", "Paired phone removed during dispatch")
    if db.execute("SELECT 1 FROM handsets WHERE workspace=? LIMIT 1", (workspace,)).fetchone():
        queued = db.execute(
            """SELECT id FROM jobs WHERE workspace=? AND provider='handset' AND status='queued' AND target_device=?""",
            (workspace, device_id),
        ).fetchall()
    else:
        queued = db.execute(
            """SELECT id FROM jobs WHERE workspace=? AND provider='handset' AND status='queued'""", (workspace,)
        ).fetchall()
    for row in queued:
        store._transition(db, row["id"], "cancelled", "Paired phone removed before dispatch")


def auth(store, db, token):
    row = db.execute(
        """SELECT id,workspace,last_seen,bridge_cellular_ready,bridge_detail
           FROM handsets WHERE token_hash=?""",
        (digest(token),),
    ).fetchone()
    if not row or not store.workspace_active(db, row["workspace"]):
        raise Problem(401, "Phone is no longer paired")
    return row


def set_limit(store, token, limit, address=""):
    """The paired phone changes the workspace's shared sending limit (what the portal shows in Settings)."""
    with store.connection() as db:
        device = auth(store, db, token)
    workspace = device["workspace"]
    effective = store.set_limit(workspace, limit, Actor(f"phone:{device['id']}", address))
    return {"limit_per_minute": effective, "sms_per_minute": phone_sms_per_minute(store, workspace)}


def activity(store, token, channel, status, recipient, since, limit, offset):
    """This phone's jobs with the same statuses the portal shows, numbers masked, no message text."""
    with store.connection() as db:
        db.execute("BEGIN")  # Same read snapshot for the count, page, and latest events.
        device = auth(store, db, token)
        filters = {
            "workspace": device["workspace"], "device": device["id"], "channel": channel,
            "recipient": recipient, "status": status, "since": since,
        }
        total = db.execute(
            """SELECT count(*) FROM jobs WHERE workspace=:workspace AND channel=:channel
               AND provider='handset' AND (target_device=:device OR provider_ref=:device)
               AND (:recipient='' OR instr(recipient,:recipient)>0)
               AND (:status='' OR status=:status) AND (:since IS NULL OR created>=:since)""",
            filters,
        ).fetchone()[0]
        rows = db.execute(
            """SELECT id,channel,recipient,status,created,updated,
                      COALESCE((SELECT detail FROM events WHERE job_id=jobs.id ORDER BY id DESC LIMIT 1), '') AS detail
               FROM jobs WHERE workspace=:workspace AND channel=:channel
               AND provider='handset' AND (target_device=:device OR provider_ref=:device)
               AND (:recipient='' OR instr(recipient,:recipient)>0)
               AND (:status='' OR status=:status) AND (:since IS NULL OR created>=:since)
               ORDER BY created DESC,id DESC LIMIT :limit OFFSET :offset""",
            {**filters, "limit": limit, "offset": offset},
        ).fetchall()
        items = []
        for row in rows:
            items.append({
                "id": row["id"], "channel": row["channel"], "recipient": store.mask(row["recipient"]),
                "status": row["status"], "created": row["created"], "updated": row["updated"],
                "detail": row["detail"],
            })
    return {"items": items, "total": total, "hasMore": offset + len(items) < total}


_PULL_QUEUE = """FROM jobs WHERE workspace=? AND provider='handset' AND status='queued'
                  AND channel IN (?,?,?) AND (target_device='' OR target_device=?)"""


def _pull_args(device, wanted):
    return (device["workspace"], *(name if name in wanted else None for name in CHANNELS), device["id"])


def _pull_channels(db, store, device, channels):
    enabled = enabled_channel_list(db, store, device["workspace"], device["id"])
    wanted = enabled if channels is None else [name for name in enabled if name in channels]
    return enabled, wanted


def _health_unchanged(device, cellular_ready, detail, installed, access_on, ready, screen_available):
    """True when recording the reported health would rewrite the same values (so no write or fsync is needed)."""
    keys = device.keys()
    if cellular_ready is not None:
        if "bridge_cellular_ready" not in keys or "bridge_detail" not in keys:
            return False
        if device["bridge_cellular_ready"] != (1 if cellular_ready else 0):
            return False
        if (device["bridge_detail"] or "") != (detail or "")[:240]:
            return False
    if not all(value is None for value in (installed, access_on, ready, screen_available)):
        if "whatsapp_ready" not in keys or "whatsapp_detail" not in keys:
            return False
        can_send = None
        if ready is not None and screen_available is not None:
            can_send = int(bool(ready and screen_available))
        if device["whatsapp_ready"] != can_send:
            return False
        if (device["whatsapp_detail"] or "") != _whatsapp_health_detail(
            installed, access_on, ready, screen_available)[:240]:
            return False
    return True


def record_bridge_health(db, device_id, cellular_ready, detail):
    if cellular_ready is None:
        return
    db.execute(
        "UPDATE handsets SET bridge_cellular_ready=?, bridge_detail=? WHERE id=?",
        (1 if cellular_ready else 0, (detail or "")[:240], device_id),
    )


def _whatsapp_health_detail(installed, access_on, ready, screen_available):
    if installed is False:
        return "WhatsApp is not installed on the phone"
    if access_on is False:
        return FAILURE_REASONS["whatsapp_access_off"]
    if ready is False:
        return "Accessibility is on; keep HTTPPhone open until Android starts the automation service"
    if screen_available is False:
        return "Screen is off or locked — unlock the phone (HTTPPhone turns the screen on when it can)"
    if ready and screen_available:
        return "Ready to claim WhatsApp jobs"
    return ""


def record_whatsapp_health(db, device_id, installed, access_on, ready, screen_available):
    if all(value is None for value in (installed, access_on, ready, screen_available)):
        return
    can_send = None
    if ready is not None and screen_available is not None:
        can_send = bool(ready and screen_available)
    db.execute(
        "UPDATE handsets SET whatsapp_ready=?, whatsapp_detail=? WHERE id=?",
        (None if can_send is None else int(can_send), _whatsapp_health_detail(
            installed, access_on, ready, screen_available)[:240], device_id),
    )


def whatsapp_jobs_waiting(db, workspace, device_id):
    return bool(db.execute(
        "SELECT 1 FROM jobs WHERE workspace=? AND provider='handset' AND status='queued' "
        "AND channel='whatsapp' AND (target_device='' OR target_device=?) LIMIT 1",
        (workspace, device_id),
    ).fetchone())


def sim_bridge_phone_issue(store, workspace):
    """When the voice engine sees the phone but its audio helper is not ready on an online handset."""
    with store.connection() as db:
        rows = db.execute(
            """SELECT bridge_cellular_ready, bridge_detail FROM handsets
               WHERE workspace=? AND last_seen>? AND channel_voice=1""",
            (workspace, time.time() - HEARTBEAT_INTERVAL_SECONDS * 3),
        ).fetchall()
    if not rows:
        return (
            "No voice-enabled phone online. Pair HTTPPhone on the same Wi‑Fi, enable Voice, "
            "and tap Start gateway."
        )
    for row in rows:
        if row["bridge_cellular_ready"] is None:
            return "Phone has not reported bridge status yet. Start the gateway and wait a few seconds."
        if row["bridge_cellular_ready"] == 0:
            detail = (row["bridge_detail"] or "").strip()
            return detail or "Phone reported the SIP bridge is not ready (check the voice helper and takeover)."
    return ""


def _pull_response(db, store, workspace, enabled, job=None, device=None):
    limit = store.rate_limit(workspace, db)
    payload = {
        "job": job,
        "dispatch_seconds": max(0, int(job["expires"] - time.time())) if job else 0,
        "sms_per_minute": _sms_share(db, workspace, limit),
        "limit_per_minute": limit,
        "enabled_channels": enabled,
    }
    settings = store.settings
    if ("voice" in enabled and settings.live_workspace == workspace and settings.sim_sip_ari_port
            and settings.sim_sip_pbx_host and len(settings.sim_sip_sip_password) >= 16):
        prefixes = ",".join(
            number.lstrip("+") for number in settings.sim_sip_numbers
        ) if settings.sim_sip_numbers else ""
        payload["sim_sip_bridge"] = {
            "server": settings.sim_sip_pbx_host,
            "port": 5060,
            "username": "httpphone-sim",
            "password": settings.sim_sip_sip_password,
            "domain": settings.sim_sip_pbx_host,
            "mute_earpiece": True,
            "allowed_prefixes": prefixes,
        }
    if device is not None and device["bridge_cellular_ready"] is not None:
        payload["bridge_health"] = {
            "cellular_ready": bool(device["bridge_cellular_ready"]),
            "detail": device["bridge_detail"] or "",
        }
    if device is not None and "voice" in enabled:
        from . import voice_readiness

        payload["voice_readiness"] = voice_readiness.lightweight_for_pull(
            store.settings,
            workspace,
            _voice_device_readiness(device),
        )
    return payload


def _voice_device_readiness(device) -> dict:
    now = time.time()
    return {
        "channel_voice": True,
        "online": device["last_seen"] > now - HEARTBEAT_INTERVAL_SECONDS * 3,
        "bridge_cellular_ready": device["bridge_cellular_ready"],
        "bridge_detail": (device["bridge_detail"] if device["bridge_detail"] else ""),
    }


def pull(
    store,
    token,
    channels=None,
    *,
    include_route=False,
    bridge_cellular_ready=None,
    bridge_detail="",
    whatsapp_installed=None,
    whatsapp_access_on=None,
    whatsapp_ready=None,
    whatsapp_screen_available=None,
):
    """Use a short read snapshot; recheck auth and queue under the write lock before claiming."""
    def present(db, device, enabled, job=None):
        response = _pull_response(db, store, device["workspace"], enabled, job, device)
        if include_route:
            response["_route"] = (device["workspace"], device["id"])
        return response

    has_health = (
        bridge_cellular_ready is not None or bridge_detail
        or whatsapp_installed is not None or whatsapp_access_on is not None
        or whatsapp_ready is not None or whatsapp_screen_available is not None
    )
    with store.connection() as db:
        db.execute("BEGIN")  # Auth, capabilities and queue presence see one consistent snapshot.
        device = auth(store, db, token)
        if device["last_seen"] > time.time() - HEARTBEAT_INTERVAL_SECONDS and (
            not has_health or _health_unchanged(
                device, bridge_cellular_ready, bridge_detail,
                whatsapp_installed, whatsapp_access_on, whatsapp_ready, whatsapp_screen_available,
            )
        ):
            enabled, wanted = _pull_channels(db, store, device, channels)
            if not wanted or not db.execute("SELECT 1 " + _PULL_QUEUE + " LIMIT 1", _pull_args(device, wanted)).fetchone():
                return present(db, device, enabled)
    with store.connection(True) as db:
        device = auth(store, db, token)
        now = time.time()
        db.execute("UPDATE handsets SET last_seen=? WHERE id=?", (now, device["id"]))
        record_bridge_health(db, device["id"], bridge_cellular_ready, bridge_detail)
        record_whatsapp_health(
            db, device["id"], whatsapp_installed, whatsapp_access_on, whatsapp_ready, whatsapp_screen_available,
        )
        device = auth(store, db, token)
        enabled, wanted = _pull_channels(db, store, device, channels)
        job = _claim_next(store, db, device, wanted) if wanted else None
        response = present(db, device, enabled, job)
        if "whatsapp" in enabled:
            response["whatsapp_jobs_waiting"] = whatsapp_jobs_waiting(db, device["workspace"], device["id"])
        return response


def _claim_next(store, db, device, wanted):
    while job := db.execute(
        "SELECT * " + _PULL_QUEUE + " ORDER BY created,id LIMIT 1",
        _pull_args(device, wanted),
    ).fetchone():
        refusal = store._dispatch_refusal(db, job)
        if refusal:
            store._transition(db, job["id"], *refusal)
            continue
        label = LABELS[job["channel"]]
        store._transition(
            db, job["id"], "dispatching", f"Paired phone claimed the {label}", provider_ref=device["id"]
        )
        job = store.readable(job)
        if job["kind"] == "otp":
            job["body"] = otp_text(store.settings, job["id"])
        keys = ("id", "channel", "recipient", "body", "sim_slot", "expires")
        payload = {key: job[key] for key in keys}
        if job.get("relay_fallback"):
            payload["relay_fallback"] = True
        return payload
    return None


def report(store, token, job_id, outcome, reason=None):
    with store.connection(True) as db:
        device = auth(store, db, token)
        job = db.execute(
            """SELECT id,channel,status FROM jobs
               WHERE id=? AND workspace=? AND provider='handset' AND provider_ref=?""",
            (job_id, device["workspace"], device["id"]),
        ).fetchone()
        if not job:
            raise Problem(404, "Job not found for this phone")
        allowed = {"sms": SMS_OUTCOMES, "voice": VOICE_OUTCOMES, "whatsapp": WHATSAPP_OUTCOMES}[job["channel"]]
        if outcome not in allowed:
            raise Problem(422, "Status is not valid for this channel")
        if job["status"] == outcome:
            return
        details = {
            "sent": "Android reported SMS sent",
            "failed": "Android reported a send, dial, or delivery failure",
            "delivered": "Android reported carrier delivery",
            "ringing": "Android dialed the recipient",
            "answered": "Android reported the call line active (it cannot tell ringing from answered)",
            "completed": "Android reported the call ended",
        }
        if job["channel"] == "whatsapp":
            details = {
                "sent": "The phone pressed Send in WhatsApp (delivery is not reported)",
                "failed": "The phone could not send the WhatsApp message",
            }
        if outcome == "failed" and reason in FAILURE_REASONS:
            details["failed"] = FAILURE_REASONS[reason]
        if job["channel"] == "sms" and outcome == "failed" and reason == "generic_failure":
            details["failed"] = "Android reported an SMS failure without a specific cause. Check the selected SIM’s outgoing SMS balance and service."
        if not store._transition(db, job_id, outcome, details[outcome]):
            raise Problem(409, "Job is not accepting this status")


def inbound(store, token, payload):
    with store.connection(True) as db:
        device = auth(store, db, token)
        workspace, device_id = device["workspace"], device["id"]
        if "sms" not in enabled_channel_list(db, store, workspace, device_id):
            raise Problem(403, "SMS is disabled for this phone")
        return store.receive_handset_inbound(
            db, workspace, device_id, payload["id"], payload["sender"], payload["message"], payload.get("received_at", ""),
        )


def sweep(store):
    now = time.time()
    # Reserve the writer only when cleanup is likely needed. The write path rechecks all deadlines.
    with store.connection() as db:
        due = db.execute(
            """SELECT EXISTS(SELECT 1 FROM handset_pairs WHERE expires<=?)
               OR EXISTS(SELECT 1 FROM jobs WHERE provider='handset'
                   AND ((status='queued' AND expires<=?) OR (status='dispatching' AND updated<?)
                     OR (channel='voice' AND status IN ('ringing','answered') AND updated<?)))""",
            (now, now, now - 120, now - 7200),
        ).fetchone()[0]
        if not due:
            return
    with store.connection(True) as db:
        db.execute("DELETE FROM handset_pairs WHERE expires<=?", (now,))
        rows = db.execute(
            """SELECT id,status,channel FROM jobs WHERE provider='handset'
               AND ((status='queued' AND expires<=?) OR (status='dispatching' AND updated<?))
               LIMIT 100""", (now, now - 120)
        ).fetchall()
        for row in rows:
            label = LABELS[row["channel"]]
            if row["status"] == "queued":
                store._transition(db, row["id"], "expired", f"Phone did not claim the {label} before its deadline")
            else:
                store._transition(db, row["id"], "unknown", f"Phone outcome missing; {label} will not be reissued")
        # A call the phone never reported as finished (phone off, app killed) would otherwise read "ringing" forever.
        for row in db.execute(
            """SELECT id FROM jobs WHERE provider='handset' AND channel='voice'
               AND status IN ('ringing','answered') AND updated<? LIMIT 100""", (now - 7200,)
        ).fetchall():
            store._transition(db, row["id"], "unknown", "Call end was never reported by the phone")
