"""Server-side WhatsApp connections owned by the configured live workspace."""
import asyncio
import hashlib
import json
import re
import time
import uuid
from uuid import UUID

from .store import Problem


def enabled(settings, workspace, provider):
    if not workspace or workspace != settings.live_workspace:
        return False
    if provider == "meta":
        return bool(settings.meta_phone and settings.meta_token and settings.meta_version)
    return bool(provider == "openwa" and settings.openwa_url and settings.openwa_key)


async def session(providers, create=False):
    settings = providers.settings
    name = "httpphone-" + hashlib.sha256(settings.live_workspace.encode()).hexdigest()[:24]
    headers = {"X-API-Key": settings.openwa_key}
    url = settings.openwa_url + "/api/sessions"
    response = await providers.client.get(url, headers=headers, params={"name": name})
    response.raise_for_status()
    record = next((row for row in response.json() if row["name"] == name), None)
    if record is None and create:
        response = await providers.client.post(url, headers=headers, json={"name": name})
        response.raise_for_status()
        record = response.json()
    return (str(UUID(record["id"])), record["status"]) if record else (None, "unlinked")


async def manage(providers, action):
    sid, status = await session(providers, create=action == "start")
    if not sid or action == "status":
        return {"status": status}
    headers = {"X-API-Key": providers.settings.openwa_key}
    url = f"{providers.settings.openwa_url}/api/sessions/{sid}/{action}"
    if action == "start":
        hook_url = providers.settings.public_url + "/callbacks/whatsapp/openwa"
        hooks = f"{providers.settings.openwa_url}/api/sessions/{sid}/webhooks"
        existing = await providers.client.get(hooks, headers=headers)
        existing.raise_for_status()
        row = next((hook for hook in existing.json() if hook["url"] == hook_url), None)
        config = {"url": hook_url, "events": ["message.received", "message.ack", "message.failed"],
                  "secret": providers.settings.openwa_hook_secret}
        if row:
            hook_id = str(UUID(row["id"]))
            updated = await providers.client.put(f"{hooks}/{hook_id}", headers=headers, json={**config, "active": True})
            updated.raise_for_status()
        else:
            added = await providers.client.post(hooks, headers=headers, json=config)
            added.raise_for_status()
        if status in {"ready", "initializing", "authenticating", "qr_ready"}:
            return {"status": status}
    if action == "qr":
        response = await providers.client.get(url, headers=headers)
        if response.status_code == 400:
            return {"status": status}
        response.raise_for_status()
        qr = response.json().get("qrCode", "")
        if not qr.startswith("data:image/png;base64,") or len(qr) > 250000:
            raise Problem(502, "Engine returned an invalid QR code")
        return {"status": status, "qr": qr}
    response = await providers.client.post(url, headers=headers)
    if response.status_code == 409 and action == "logout":
        raise Problem(409, "The engine could not confirm unlinking. Check WhatsApp Linked devices.")
    response.raise_for_status()
    return {"status": (await session(providers))[1]}


async def send(providers, job):
    settings = providers.settings
    if job["provider"] == "meta":
        url = f"https://graph.facebook.com/{settings.meta_version}/{settings.meta_phone}/messages"
        headers = {"Authorization": "Bearer " + settings.meta_token}
        payload = {"messaging_product": "whatsapp", "to": job["recipient"].lstrip("+"),
                   "type": "text", "text": {"body": job["body"]}}
    else:
        sid, _ = await session(providers)
        if not sid:
            await providers.change(job, "failed", "Link the WhatsApp account in Connections")
            return
        url = f"{settings.openwa_url}/api/sessions/{sid}/messages/send-text"
        headers = {"X-API-Key": settings.openwa_key, "Idempotency-Key": job["id"]}
        payload = {"chatId": job["recipient"].lstrip("+") + "@c.us", "text": job["body"], "linkPreview": False}
    media = job.get("media")
    if template := job.get("template"):
        payload.pop("text")
        body = {"name": template["name"], "language": {"code": template["language"]}}
        if template["parameters"]:
            body["components"] = [{"type": "body", "parameters": [
                {"type": "text", "text": value} for value in template["parameters"]]}]
        payload.update(type="template", template=body)
    elif media and job["provider"] == "meta":
        payload.pop("text")
        payload.update(type="image", image={"id": media["id"], "caption": job["body"]})
    elif media:
        url = url.removesuffix("send-text") + "send-image"
        payload = {"chatId": payload["chatId"], "base64": media["base64"], "mimetype": media["mimetype"], "caption": job["body"]}
    if not await asyncio.to_thread(providers.store.confirm_dispatch, job):
        return
    response = await providers.client.post(url, headers=headers, json=payload)
    if 400 <= response.status_code < 500 and response.status_code != 408:
        await providers.change(job, "failed", f"WhatsApp rejected the request (HTTP {response.status_code})")
        return
    response.raise_for_status()
    data = response.json()
    ref = data["messages"][0]["id"] if job["provider"] == "meta" and data.get("messages") else data.get("messageId")
    if not isinstance(ref, str) or not ref:
        raise ValueError("Missing message ID")
    await providers.change(job, "provider_accepted", "WhatsApp accepted the message", ref)


def validate_image(provider, media):
    import base64
    if provider == "meta" and media.id and not (media.base64 or media.mimetype):
        return
    if provider == "openwa" and media.base64 and media.mimetype and not media.id:
        try:
            data = base64.b64decode(media.base64, validate=True)
            prefix = bytes.fromhex("89504e470d0a1a0a" if media.mimetype == "image/png" else "ffd8ff")
            if data.startswith(prefix):
                return
        except ValueError:
            pass
    raise Problem(422, "Supply a Meta image ID or a base64 JPEG/PNG for the linked testing account")


def apply_receipts(store, db, workspace, provider, ref):
    row = db.execute("SELECT id,status FROM jobs WHERE workspace=? AND provider=? AND provider_ref=? AND kind='service'",
                     (workspace, provider, ref)).fetchone()
    if not row:
        return
    pending = {r[0] for r in db.execute(
        "SELECT status FROM whatsapp_receipts WHERE workspace=? AND provider=? AND ref=?", (workspace, provider, ref))}
    for status in ("sent", "delivered", "read", "failed"):
        if status not in pending:
            continue
        if status == "read":
            store._transition(db, row["id"], "delivered", "WhatsApp confirmed receipt")
            if db.execute("UPDATE jobs SET status='read',updated=? WHERE id=? AND status='delivered'",
                          (time.time(), row["id"])).rowcount:
                store._event(db, row["id"], "read", "WhatsApp read receipt", time.time())
        else:
            store._transition(db, row["id"], status, "WhatsApp delivery update")
    db.execute("DELETE FROM whatsapp_receipts WHERE workspace=? AND provider=? AND ref=?", (workspace, provider, ref))


def persist(store, provider, events):
    workspace = store.settings.live_workspace
    now = time.time()
    with store.connection(True) as db:
        for ref, status, sender, text in events:
            if not isinstance(ref, str) or not 0 < len(ref) <= 256:
                continue
            if status in {"sent", "delivered", "read", "failed"}:
                db.execute("INSERT OR IGNORE INTO whatsapp_receipts VALUES (?,?,?,?,?)", (workspace, provider, ref, status, now))
                apply_receipts(store, db, workspace, provider, ref)
            elif status == "received" and re.fullmatch(r"[1-9][0-9]{7,14}", sender):
                recipient = "+" + sender
                key = hashlib.sha256((provider + ":" + ref).encode()).hexdigest()
                # A colon-containing internal prefix is reserved against public dispatch.
                idem = "campaign:wa-in:" + key
                if db.execute("SELECT 1 FROM jobs WHERE workspace=? AND idem=?", (workspace, idem)).fetchone():
                    continue
                job_id = uuid.uuid4().hex
                db.execute("""INSERT INTO jobs(id,workspace,channel,provider,recipient,body,agent,status,idem,
                    fingerprint,created,updated,expires,kind) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (job_id, workspace, "whatsapp", provider, recipient, store.vault.seal(text[:4000]), "",
                     "received", idem, key, now, now, now, "inbound"))
                store._event(db, job_id, "received", "Incoming WhatsApp message", now)
                store._queue_inbound_webhook(db, workspace, provider, "", key, recipient, text, "", now, "whatsapp")
                if text.strip().upper() in {"STOP", "UNSUBSCRIBE"}:
                    db.execute("DELETE FROM consents WHERE workspace=? AND recipient=? AND channel='whatsapp'", (workspace, recipient))
                    db.execute("UPDATE marketing SET allowed=0,updated=? WHERE workspace=? AND recipient=? AND channel='whatsapp'",
                               (now, workspace, recipient))


async def receive(providers, provider, body):
    data = json.loads(body)
    events = []
    if provider == "meta":
        if data.get("object") != "whatsapp_business_account":
            return
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                if change.get("field") != "messages" or value.get("metadata", {}).get("phone_number_id") != providers.settings.meta_phone:
                    continue
                for item in value.get("statuses", []):
                    events.append((item["id"], item["status"], "", ""))
                for item in value.get("messages", []):
                    typ = item.get("type", "unknown")
                    detail = item.get(typ, {})
                    text = detail.get("body") or detail.get("caption") or f"[{typ}]"
                    events.append((item["id"], "received", item["from"], text))
    else:
        sid, _ = await session(providers)
        if not sid or data.get("sessionId") != sid:
            return
        item = data["data"]
        if data["event"] in {"message.ack", "message.failed"}:
            events.append((item.get("messageId") or item.get("id"),
                           "failed" if data["event"] == "message.failed" else item.get("status"), "", ""))
        elif data["event"] == "message.received" and not item.get("fromMe") and item.get("kind") == "individual":
            sender = item.get("senderPhone") or item.get("from", "").removesuffix("@c.us").removesuffix("@s.whatsapp.net")
            events.append((item["id"], "received", sender, item.get("body") or f"[{item.get('type', 'unknown')}]"))
    await asyncio.to_thread(persist, providers.store, provider, events)
