import asyncio
import hmac
import json
import logging
import time
from urllib.parse import quote
from uuid import UUID

import httpx

from . import whatsapp
from .backup import backup_if_due
from .handset import sweep
from .webcall import join_url

LOG = logging.getLogger("httpphone")

ANDROID_STATES = {
    "pending": "provider_accepted", "processed": "provider_accepted",
    "sent": "sent", "delivered": "delivered", "failed": "failed",
}


class Providers:
    def __init__(self, store, client: httpx.AsyncClient | None = None, *,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.store = store
        self.settings = store.settings
        self._client = client
        self._owns_client = client is None
        self._transport = transport
        self.bluetooth_wake = asyncio.Event()
        self.webhook_wake = asyncio.Event()
        self.web_calls = None  # set by the application: the registry of live browser calls
        self.sim_sip = None

    @property
    def client(self):
        # Only Android Local Server and webhook sends require an outbound HTTP client.
        # This is accessed on the gateway event loop and construction does not yield.
        if self._client is None:
            self._client = httpx.AsyncClient(transport=self._transport, timeout=6, trust_env=False)
        return self._client

    async def close(self):
        if self._owns_client and self._client is not None:
            await self._client.aclose()

    def available(self, workspace, provider):
        if provider in {"meta", "openwa"}:
            return whatsapp.enabled(self.settings, workspace, provider)
        if provider == "sim_sip":
            return self.sim_sip is not None and workspace == self.settings.live_workspace
        if provider == "bluetooth":
            return bool(workspace == self.settings.live_workspace
                        and self.settings.bluetooth_ai_port and len(self.settings.bluetooth_ai_secret) >= 32)
        if provider == "web":
            return self.settings.web_calls
        if provider == "handset":
            return True
        return (
            provider == "android" and self.settings.android and self.settings.cloud_routes_for(workspace)
        )

    async def change(self, job, state, detail, ref=""):
        await asyncio.to_thread(self.store.transition, job["id"], state, detail, ref)

    async def submit(self, job):
        try:
            if not self.available(job["workspace"], job["provider"]):
                await self.change(job, "failed", "Provider configuration is unavailable")
            elif job["provider"] in {"meta", "openwa"}:
                await whatsapp.send(self, job)
            elif job["provider"] == "android":
                await self.send_android(job)
            elif job["provider"] == "bluetooth":
                try:
                    await self.submit_bluetooth(job)
                finally:
                    self.bluetooth_wake.set()
            elif job["provider"] == "web":
                await self.open_web_call(job)
            elif job["provider"] == "sim_sip":
                await self.sim_sip.submit(job)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            await self.change(job, "unknown", "Provider outcome unavailable; dispatch will not be repeated")

    @property
    def bluetooth_api(self):
        return f"http://127.0.0.1:{self.settings.bluetooth_ai_port}/api/internal/httpphone/calls"

    @property
    def bluetooth_headers(self):
        return {"X-HTTPPhone-Bridge-Token": self.settings.bluetooth_ai_secret}

    async def submit_bluetooth(self, job):
        if not await asyncio.to_thread(self.store.confirm_dispatch, job):
            return
        try:
            response = await self.client.post(self.bluetooth_api, headers=self.bluetooth_headers, json={
                "job_id": job["id"], "recipient": job["recipient"], "expires": job["expires"],
            })
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            await self.change(job, "failed", "The local Bluetooth voice bridge is unreachable")
            return
        refusal = {
            401: "Bluetooth voice bridge credentials do not match",
            403: "The recipient is not approved for live Bluetooth test calls",
            404: "The Bluetooth bridge or assigned agent is unavailable",
            409: "The Bluetooth bridge is busy or not configured",
            410: "The dispatch deadline passed",
            422: "The bridge rejected the call request",
            429: "The Bluetooth bridge test call limit was reached",
        }
        if response.status_code in refusal:
            state = "expired" if response.status_code == 410 else "failed"
            await self.change(job, state, refusal[response.status_code])
            return
        response.raise_for_status()
        await self.apply_bluetooth_status(job, response.json())

    async def apply_bluetooth_status(self, job, data):
        if data.get("session_id") != str(UUID(hex=job["id"])):
            raise ValueError("Bridge returned a different call ID")
        result = {
            "submitted": ("provider_accepted", "Accepted by the Bluetooth call bridge"),
            "pending_runtime": ("unknown", "Bridge submission is uncertain; check status before retrying"),
            "answered": ("answered", "Bluetooth call audio connected to the AI agent"),
            "completed": ("completed", "Bluetooth AI call ended"),
            "failed": ("failed", "The Bluetooth AI call did not complete"),
            "no_audio": ("failed", "No call audio connected; check the recipient and Bluetooth route"),
        }.get(data.get("status"))
        if not result:
            raise ValueError("Unknown bridge status")
        # A short call can finish between polls. Emit the observed answer before the terminal event.
        if data.get("audio_connected") is True and result[0] in {"completed", "failed"}:
            await self.change(job, "answered", "Bluetooth call audio connected to the AI agent")
        if result[0] != job["status"]:
            await self.change(job, *result, ref=data["session_id"])

    async def reconcile_bluetooth(self, job):
        if not self.available(job["workspace"], "bluetooth"):
            return
        try:
            response = await self.client.get(
                f"{self.bluetooth_api}/{job['id']}", headers=self.bluetooth_headers
            )
            if response.status_code == 404 and time.time() > job["expires"] + 15:
                await self.change(job, "failed", "No call was found on the Bluetooth bridge")
            elif response.is_success:
                await self.apply_bluetooth_status(job, response.json())
            elif time.time() > job["expires"] + 660:
                await self.change(job, "unknown", "Could not verify the final Bluetooth call status")
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            if time.time() > job["expires"] + 660:
                await self.change(job, "unknown", "Could not verify the final Bluetooth call status")
        finally:
            await asyncio.to_thread(self.store.touch, job["id"])

    async def open_web_call(self, job):
        """A web call "rings" when its join link is ready; it is answered when the person opens it."""
        if not await asyncio.to_thread(self.store.confirm_dispatch, job):
            return
        if job["expires"] - time.time() < 5:
            await self.change(job, "expired", "Dispatch deadline passed")
            return
        await self.change(job, "ringing", "Call link ready; waiting for the person to join")
        if job["invite"]:
            link = join_url(self.settings.public_url, self.web_calls.token(job["id"]))
            await asyncio.to_thread(self.store.web_invitation, job, f"Your call is ready. Tap to join: {link}")

    @property
    def android_auth(self):
        return (self.settings.sms_user, self.settings.sms_pass)

    async def send_android(self, job):
        if not await asyncio.to_thread(self.store.confirm_dispatch, job):
            return
        remaining = int(job["expires"] - time.time())
        if remaining < 1:
            await self.change(job, "expired", "Dispatch deadline passed")
            return
        payload = {
            "id": job["id"], "phoneNumbers": [job["recipient"]], "ttl": remaining,
            "textMessage": {"text": job["body"]},
        }
        if job["sim_slot"] is not None:
            payload["simNumber"] = job["sim_slot"]
        try:
            response = await self.client.post(
                f"{self.settings.sms_url}/messages", auth=self.android_auth, json=payload
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            # No request bytes were sent. Read/write errors are ambiguous and go to reconciliation.
            await asyncio.to_thread(self.store.defer_android_connection, job)
            return
        if response.status_code in (400, 401, 403, 422, 429):
            await self.change(job, "failed", "Android gateway rejected the request")
            return
        response.raise_for_status()
        data = response.json()
        ref = data["id"]
        if not isinstance(ref, str) or not ref:
            raise ValueError("Invalid provider ID")
        state = ANDROID_STATES.get(str(data.get("state", "")).lower(), "provider_accepted")
        await self.change(job, state, "Android gateway reported status", ref)

    async def android_health(self):
        response = await self.client.get(f"{self.settings.sms_url}/health", auth=self.android_auth)
        if response.status_code not in (200, 503):
            response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict) or result.get("status") not in ("pass", "warn", "fail"):
            raise ValueError("Unrecognized health response")
        return {"status": result["status"]}

    async def read_inbox(self, limit):
        response = await self.client.get(
            f"{self.settings.sms_url}/inbox", params={"type": "SMS", "limit": limit}, auth=self.android_auth
        )
        response.raise_for_status()
        return response.json()

    async def reconcile(self, job):
        if not self.available(job["workspace"], "android"):
            return
        ref = job["provider_ref"] or job["id"]
        try:
            response = await self.client.get(
                f"{self.settings.sms_url}/messages/{quote(ref, safe='')}", auth=self.android_auth
            )
            response.raise_for_status()
            state = ANDROID_STATES.get(str(response.json().get("state", "")).lower())
            if state:
                await self.change(job, state, "Android gateway reported status")
        except (httpx.HTTPError, ValueError, AttributeError):
            pass
        finally:
            await asyncio.to_thread(self.store.touch, job["id"])

    async def post_signed(self, url, secret, payload):
        body = json.dumps(payload, separators=(",", ":")).encode() if isinstance(payload, dict) else payload
        timestamp = str(int(time.time()))
        signed = timestamp.encode() + b"." + body
        signature = hmac.digest(secret.encode(), signed, "sha256").hex()
        try:
            result = await self.client.post(url, content=body, headers={
                "Content-Type": "application/json", "X-Connect-Timestamp": timestamp,
                "X-Connect-Signature": "sha256=" + signature,
            })
            return result.is_success
        except httpx.HTTPError:
            return False

    async def deliver(self, event):
        payload = {
            key: event[key] for key in ("event_id", "job_id", "status", "created", "channel", "provider", "workspace")
        }
        payload["delivery_id"] = f'{event["job_id"]}:{event["event_id"]}'
        success = await self.post_signed(event["webhook_url"], event["webhook_secret"], payload)
        await asyncio.to_thread(self.store.finish_delivery, event["event_id"], event["attempt"] + 1, success)

    async def deliver_outbox(self, item):
        success = await self.post_signed(item["webhook_url"], item["webhook_secret"], item["body"].encode())
        await asyncio.to_thread(self.store.finish_outbox, item["id"], item["attempt"] + 1, success)

    @staticmethod
    def idle_delay(due):
        # A bounded fallback handles wall-clock jumps and out-of-band maintenance.
        return 30 if due is None else min(30, max(.05, due - time.time()))

    async def drain(self, channel, wake):
        while True:
            wake.clear()
            try:
                while job := await asyncio.to_thread(self.store.claim, channel):
                    await self.submit(job)
                delay = self.idle_delay(await asyncio.to_thread(self.store.next_dispatch_due, channel))
            except Exception:
                # A transient fault (for example SQLite write contention) must not end the dispatch worker.
                LOG.exception("Dispatch worker for %s recovered from an error", channel)
                await asyncio.sleep(1)
                delay = .05
            try:
                await asyncio.wait_for(wake.wait(), timeout=delay)
            except TimeoutError:
                pass

    def backup(self):
        """Scheduled verified backup; a failure is logged loudly and never stops the gateway."""
        settings = self.settings
        try:
            made = backup_if_due(settings.db, settings.backups, settings.backup_keep, settings.backup_hours)
            if made:
                LOG.info("Database backup written to %s", made)
        except Exception:
            LOG.exception("Scheduled database backup FAILED; check free disk space and permissions on %s", settings.backups)

    async def maintenance(self):
        prune_after = 0
        while True:
            try:
                if self.settings.android:
                    for job in await asyncio.to_thread(self.store.reconcile_candidates):
                        await self.reconcile(job)
                await asyncio.to_thread(sweep, self.store)
                await asyncio.to_thread(self.store.sweep_web_calls, set(self.web_calls.active))
                if time.monotonic() >= prune_after:
                    await asyncio.to_thread(self.store.prune)
                    prune_after = time.monotonic() + 3600
                    await asyncio.to_thread(self.backup)
            except Exception:
                LOG.exception("Maintenance worker recovered from an error")
            await asyncio.sleep(5)

    async def bluetooth_worker(self):
        """Poll promptly only while jobs are active; wake immediately on a fresh attempt."""
        delay = 1
        while True:
            self.bluetooth_wake.clear()
            try:
                rows = await asyncio.to_thread(
                    self.store.bluetooth_candidates, self.settings.live_workspace,
                )
                for job in rows:
                    await self.reconcile_bluetooth(job)
                delay = 1 if rows else 10
            except Exception:
                LOG.exception("Bluetooth status worker recovered from an error")
                delay = 1
            try:
                await asyncio.wait_for(self.bluetooth_wake.wait(), timeout=delay)
            except TimeoutError:
                pass

    async def webhook_worker(self):
        while True:
            self.webhook_wake.clear()
            try:
                due = await asyncio.to_thread(self.store.next_webhook_due)
                if due is not None and due <= time.time():
                    event = await asyncio.to_thread(self.store.next_delivery)
                    if event:
                        await self.deliver(event)
                        continue
                    outbox = await asyncio.to_thread(self.store.next_outbox)
                    if outbox:
                        await self.deliver_outbox(outbox)
                        continue
                    # A route may have been disabled since the pending-delivery lookup.
                    await asyncio.sleep(.05)
                    continue
                delay = self.idle_delay(due)
            except Exception:
                LOG.exception("Webhook worker recovered from an error")
                await asyncio.sleep(1)
                continue
            try:
                await asyncio.wait_for(self.webhook_wake.wait(), timeout=delay)
            except TimeoutError:
                pass
