import asyncio
import fcntl
import hmac
import logging
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, FastAPI, Header, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES, GZipMiddleware
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import accounts, business, handset, lab, signin, voiceagents, webcall
from .call_audio import CallAudio
from .config import Settings
from .providers import Providers
from .sim_sip import SimSIP
from . import whatsapp
from .store import ACTIVE, FINAL, KEEP, MAX_LIMIT_PER_MINUTE, Actor, Problem, Store
from .throttle import Throttle

security_log = logging.getLogger("httpphone.security")

Channel = Literal["sms", "voice", "whatsapp"]
Phone = Annotated[str, Field(pattern=r"^\+[1-9][0-9]{7,14}$")]
bearer = HTTPBearer(auto_error=False)


# Phone ids are random uuid4 hex strings (32 characters).
PHONE_ID_PATTERN = r"^[0-9a-f]{32}$"
VOICE_WAIT_MAX_MS = 12_000
VOICE_WAITERS_MAX = 64

class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class WhatsAppImage(Input):
    id: str | None = Field(default=None, pattern=r"^[0-9]{1,64}$")
    base64: str | None = Field(default=None, min_length=8, max_length=65536, pattern=r"^[A-Za-z0-9+/]+={0,2}$")
    mimetype: Literal["image/jpeg", "image/png"] | None = None


class WhatsAppTemplate(Input):
    name: str = Field(pattern=r"^[a-z0-9_]{1,128}$")
    language: str = Field(pattern=r"^[a-z]{2,3}(_[A-Z]{2})?$")
    parameters: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(default_factory=list, max_length=20)


class SMS(Input):
    """Outbound SMS or WhatsApp text."""
    media: WhatsAppImage | None = None
    template: WhatsAppTemplate | None = None
    channel: Literal["sms", "whatsapp"] = "sms"
    recipient: Phone
    text: str = Field(min_length=1, max_length=1200)
    provider: Literal["android", "handset", "meta", "openwa"] = "handset"
    sim_slot: int | None = Field(default=None, ge=1, le=2)
    ttl: int = Field(default=300, ge=30, le=86400)
    device: str | None = Field(default=None, pattern=PHONE_ID_PATTERN)  # provider handset: send from this phone only


class Call(Input):
    recipient: Phone
    agent: str = Field(default="", max_length=100, pattern=r"^[a-zA-Z0-9._-]*$")
    text: str = Field(default="", max_length=600)
    provider: Literal["handset", "web", "bluetooth", "sim_sip"] = "handset"
    sim_slot: int | None = Field(default=None, ge=1, le=2)
    ttl: int = Field(default=600, ge=30, le=3600)
    device: str | None = Field(default=None, pattern=PHONE_ID_PATTERN)  # provider handset: call from this phone only
    invite: bool = False  # web calls only: text the join link to the recipient through the paired phone
    relay_fallback: bool = False  # handset voice only: mute local earpiece on the phone (no SIM bridge audio)


class Consent(Input):
    recipient: Phone
    channel: Channel
    evidence: str = Field(default="", max_length=400)


class HandsetTestCall(Input):
    recipient: Phone
    provider: Literal["handset", "sim_sip"] = "sim_sip"
    agent: str = Field(default="welcome", max_length=100, pattern=r"^[a-zA-Z0-9._-]*$")


class Preferences(Input):
    sms: bool
    voice: bool
    whatsapp: bool = True
    limit_per_minute: int | None = Field(default=None, ge=1, le=MAX_LIMIT_PER_MINUTE)


class WhatsAppMessage(Input):
    media: WhatsAppImage | None = None
    template: WhatsAppTemplate | None = None
    recipient: Phone
    text: str = Field(default="", max_length=1000)
    provider: Literal["handset", "meta", "openwa"] = "handset"
    ttl: int = Field(default=300, ge=30, le=86400)
    device: str | None = Field(default=None, pattern=PHONE_ID_PATTERN)  # provider handset: send from this phone only


class AndroidPayload(BaseModel):
    messageId: str = Field(min_length=1, max_length=128)
    recipient: str | None = Field(default=None, max_length=80)
    sender: str | None = Field(default=None, max_length=80)
    message: str | None = Field(default=None, max_length=12000)
    receivedAt: str | None = Field(default=None, max_length=80)


class AndroidEvent(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    deviceId: str = Field(min_length=1, max_length=128)
    event: Literal["sms:received", "sms:sent", "sms:delivered", "sms:failed"]
    payload: AndroidPayload


class Key(Input):
    name: str = Field(min_length=1, max_length=60)
    scope: Literal["admin", "read", "dispatch", "otp", "marketing", "optout"]
    device: str | None = Field(default=None, pattern=PHONE_ID_PATTERN)


HANDSET_PROVIDERS = frozenset({"handset", "handset_whatsapp"})


def apply_key_device(request: Request, provider: str, device: str | None) -> str | None:
    """When an API key is tied to one phone, handset jobs must use that phone; cloud jobs must not set device."""
    bound = getattr(request.state, "key_device", "") or ""
    if not bound:
        return device
    if provider in {"openwa", "meta"}:
        raise Problem(403, "Server messaging requires a workspace key")
    if provider in HANDSET_PROVIDERS:
        if device and device != bound:
            raise Problem(403, "This API key is tied to a different phone")
        return bound
    if device:
        raise Problem(403, "This API key is tied to one phone and cannot set device on cloud routes")
    return device


class PhonePair(Input):
    code: str = Field(pattern=r"^\d{6,8}$")
    name: str = Field(min_length=1, max_length=70)
    channels: list[Literal["sms", "voice", "whatsapp"]] | None = Field(default=None, min_length=1, max_length=3)


class PhonePull(Input):
    channels: list[Literal["sms", "voice", "whatsapp"]] | None = Field(default=None, max_length=3)
    wait_ms: int = Field(default=0, ge=0, le=VOICE_WAIT_MAX_MS)
    bridge_cellular_ready: bool | None = None
    bridge_detail: str = Field(default="", max_length=240)
    whatsapp_installed: bool | None = None
    whatsapp_access_on: bool | None = None
    whatsapp_ready: bool | None = None
    whatsapp_screen_available: bool | None = None


class PairingCode(Input):
    phone_label: str = Field(default="", max_length=70)
    sms: bool | None = None
    voice: bool | None = None
    whatsapp: bool | None = None
    webhook_url: str | None = Field(default=None, max_length=500)
    webhook_secret: str | None = Field(default=None, max_length=256)


class DeviceChannels(Input):
    sms: bool
    voice: bool
    whatsapp: bool


class PhoneLimit(Input):
    limit_per_minute: int = Field(ge=1, le=handset.SMS_PHONE_CEILING)


class PhoneResult(Input):
    status: Literal["sent", "failed", "delivered", "ringing", "answered", "completed"]
    reason: Literal["sms_limit", "radio_off", "no_service", "invalid_message", "generic_failure", "permission",
                    "sim_unavailable", "delivery_failed", "message_too_long", "dial_failed",
                    "whatsapp_missing", "whatsapp_access_off", "not_on_whatsapp", "whatsapp_timeout",
                    "whatsapp_unconfirmed", "whatsapp_screen_locked"] | None = None


class PhoneActivity(Input):
    channel: Literal["sms", "voice", "whatsapp"]
    status: str = Field(default="", max_length=24)
    recipient: str = Field(default="", max_length=16, pattern=r"^[+0-9]*$")
    since: float | None = Field(default=None, ge=0, le=4102444800, allow_inf_nan=False)
    limit: int = Field(default=20, ge=1, le=50)
    offset: int = Field(default=0, ge=0, le=10000)


class HandsetInbound(Input):
    id: str = Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    sender: str = Field(min_length=1, max_length=80)
    message: str = Field(default="", max_length=12000)
    received_at: str = Field(default="", max_length=80)


class WebhookSettings(Input):
    url: str = Field(min_length=12, max_length=500)
    secret: str = Field(min_length=32, max_length=256)
    enabled: bool = True


class OTPStart(Input):
    recipient: Phone
    purpose: str = Field(min_length=1, max_length=60, pattern=r"^[A-Za-z0-9._-]+$")
    provider: Literal["handset", "handset_whatsapp"] = "handset"
    device: str | None = Field(default=None, pattern=PHONE_ID_PATTERN)


class OTPVerify(Input):
    code: str = Field(pattern=r"^[0-9]{6}$")


class Marketing(Input):
    recipient: Phone
    channel: Channel
    allowed: bool
    evidence: str = Field(min_length=1, max_length=400)


class OptOut(Input):
    recipient: Phone
    channel: Channel
    evidence: str = Field(min_length=1, max_length=400)


class Campaign(Input):
    name: str = Field(min_length=1, max_length=80)
    channel: Channel
    provider: Literal["handset"] = "handset"
    text: str = Field(default="", max_length=1200)
    recipients: list[Phone] = Field(min_length=1, max_length=business.CAMPAIGN_CAP)


def client_address(request: Request) -> str:
    """The caller's address. Forwarding headers count only for the proxy hops listed in HTTPPHONE_TRUST_PROXY."""
    hops = request.app.state.store.settings.trust_proxy
    if hops:
        parts = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]
        if len(parts) >= hops:
            return re.sub(r"[^0-9A-Fa-f:.]", "", parts[-hops])[:45] or "unknown"
    return request.client.host if request.client else "unknown"


def uses_https(request: Request) -> bool:
    if request.app.state.store.settings.trust_proxy:
        return request.headers.get("x-forwarded-proto", "").split(",")[-1].strip().lower() == "https"
    return request.url.scheme == "https"




def actor(request: Request) -> Actor:
    return Actor(getattr(request.state, "actor", "anonymous"), client_address(request))


def identity(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
):
    if credentials is None:
        # No Bearer key: the portal's cookie session (a signed-in administrator account) is the credential.
        session = signin.session_from_request(request, uses_https)
        if session:
            request.state.actor = f"user:{session['username']}"
            request.state.key_device = ""
            return session["workspace"], "admin"
        if signin.local_open_enabled() and not signin.cross_site_browser_request(request):
            settings = request.app.state.store.settings
            request.state.actor = "local-open"
            request.state.key_device = ""
            return settings.live_workspace or "local", "admin"
    workspace, scope, who, device = request.app.state.store.authenticate_actor(
        credentials.credentials if credentials else ""
    )
    request.state.actor = who
    request.state.key_device = device
    return workspace, scope


def permit(required):
    def dependency(user=Depends(identity)):
        workspace, scope = user
        if scope not in ({"admin", "read", "dispatch"} if required == "read" else {"admin", required}):
            raise Problem(403, "The key does not have the required scope")
        return workspace
    return dependency


def permit_call_audio(user=Depends(identity)):
    workspace, scope = user
    if scope not in {"admin", "dispatch"}:
        raise Problem(403, "The key does not have the required scope")
    return workspace


class HashedStaticFiles(StaticFiles):
    """Vite writes a content hash into every /assets file name, so browsers may cache them forever."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        if response.status_code in (200, 304):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def create_app(settings=None, transport=None):
    # All app-side waiting is bounded and stays on the event loop, never on a SQLite connection.
    waiting_calls: dict[tuple[str, str], asyncio.Event] = {}
    voice_revision = 0

    def wake_phones(workspace: str):
        nonlocal voice_revision
        voice_revision += 1
        for route, event in waiting_calls.items():
            if route[0] == workspace:
                event.set()

    @asynccontextmanager
    async def lifespan(app):
        settings_ = settings or Settings.load()
        with open(settings_.db + ".lock", "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RuntimeError("Run a single gateway process per database") from error
            store = app.state.store = Store(settings_)
            store.initialize()
            app.state.web_calls = webcall.WebCalls(store)
            if not store.vault.enabled:
                security_log.warning("HTTPPHONE_DATA_KEY is not set: webhook secrets and message text are stored unencrypted")
            setup = accounts.ensure_setup_code(store)
            if setup:
                security_log.warning(
                    "Account setup code: %s\nOpen the portal and paste this code into Setup code to create the first account. "
                    "Keep this log private. The code stops working once the first account exists.", accounts.read_setup_code(store))
            if not settings_.require_https:
                security_log.warning("HTTPPHONE_REQUIRE_HTTPS is not set: run behind a TLS proxy and enable it in production")
            wake = app.state.wake = {channel: asyncio.Event() for channel in ("sms", "voice", "whatsapp")}
            providers = app.state.providers = Providers(store, transport=transport)
            providers.web_calls = app.state.web_calls
            loop = asyncio.get_running_loop()

            def wake_webhooks():
                if not loop.is_closed():
                    try:
                        loop.call_soon_threadsafe(providers.webhook_wake.set)
                    except RuntimeError:
                        if not loop.is_closed():
                            raise

            store.webhook_committed = wake_webhooks
            audio_server = None
            app.state.call_audio = None
            if settings_.call_audio_port:
                relay = CallAudio(settings_.call_audio_upstream_port)
                audio_server = await asyncio.start_server(relay.relay, "127.0.0.1", settings_.call_audio_port)
                app.state.call_audio = relay
            sim_server = None
            if settings_.sim_sip_audio_port:
                providers.sim_sip = SimSIP(providers, app.state.web_calls.agents)
                try:
                    await providers.sim_sip.recover()
                    sim_server = await asyncio.start_server(
                        providers.sim_sip.serve_audio, "127.0.0.1", settings_.sim_sip_audio_port,
                    )
                except OSError:
                    if audio_server is not None:
                        audio_server.close()
                        await audio_server.wait_closed()
                    raise
            tasks = [asyncio.create_task(providers.drain(channel, event), name=channel)
                     for channel, event in wake.items()]
            tasks.append(asyncio.create_task(providers.maintenance(), name="maintenance"))
            tasks.append(asyncio.create_task(providers.webhook_worker(), name="webhooks"))
            if providers.available(settings_.live_workspace, "bluetooth"):
                tasks.append(asyncio.create_task(providers.bluetooth_worker(), name="bluetooth-status"))
            app.state.tasks = tasks
            try:
                yield
            finally:
                store.webhook_committed = None
                if audio_server is not None:
                    audio_server.close()
                    await app.state.call_audio.close()
                    await audio_server.wait_closed()
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                if sim_server is not None:
                    sim_server.close()
                    await providers.sim_sip.close()
                    await sim_server.wait_closed()
                await providers.close()

    app = FastAPI(title="HTTPPhone", version="0.2.0", lifespan=lifespan)
    # Compress portal JS/CSS/JSON (the main bundle is ~400 KB raw). Level 6 saves most of the bytes at far less CPU
    # than level 9. Live call audio and APK downloads are already compact or streamed, so leave them untouched.
    app.add_middleware(
        GZipMiddleware, minimum_size=1024, compresslevel=6,
        exclude_content_types=DEFAULT_EXCLUDED_CONTENT_TYPES + (
            "application/octet-stream", "application/vnd.android.package-archive",
        ),
    )
    app.state.throttle = Throttle()
    app.state.challenges = accounts.Challenges()
    signin.mount(app, client_address, uses_https, permit)
    webcall.mount(app, client_address, uses_https)

    @app.middleware("http")
    async def no_store(request, call_next):
        secure = uses_https(request)
        if request.app.state.store.settings.require_https and not secure and request.url.path != "/health":
            return JSONResponse({"detail": "HTTPS is required. Use the https:// address."}, status_code=400,
                                headers={"Cache-Control": "no-store"})
        response = await call_next(request)
        if secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if request.url.path.startswith(("/v1/", "/api/v1/")):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path == "/":
            sip_wss = request.app.state.store.settings.sip_wss_url
            sip_origin = f" wss://{urlsplit(sip_wss).netloc}" if sip_wss else ""
            response.headers["Content-Security-Policy"] = (
                f"default-src 'self'; connect-src 'self'{sip_origin}; img-src 'self' data:; "
                "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
            )
        return response

    @app.exception_handler(Problem)
    async def gateway_error(request, error):
        if error.status == 401:
            address = client_address(request)
            if request.url.path == "/v1/handset/pair":
                request.app.state.throttle.pair_failed(address)
                security_log.warning("Failed phone pairing attempt from %s", address)
            elif (blocked := request.app.state.throttle.credential_failed(address)):
                security_log.warning("Repeated rejected credentials from %s", address)
                error = blocked
        headers = {"WWW-Authenticate": "Bearer"} if error.status == 401 else (
            {"Retry-After": "1"} if error.status == 503 else None)
        if error.headers:
            headers = {**(headers or {}), **error.headers}
        return JSONResponse({"detail": error.detail}, status_code=error.status, headers=headers)

    def bad_signature(request, detail):
        """403 for a bad webhook signature; 429 once an address keeps sending them."""
        address = client_address(request)
        blocked = app.state.throttle.signature_failed(address)
        security_log.warning("Rejected webhook signature from %s on %s", address, request.url.path)
        return blocked or Problem(403, detail)

    @app.get("/health")
    def health(request: Request):
        if any(task.done() for task in request.app.state.tasks):
            raise Problem(503, "A gateway worker is unavailable")
        return {"status": "ok"}

    def visible_phones(request, workspace):
        data = handset.status(request.app.state.store, workspace)
        bound = getattr(request.state, "key_device", "") or ""
        if bound:
            data["phones"] = [phone for phone in data["phones"] if phone["id"] == bound]
            if not data["phones"]:
                raise Problem(403, "This key is not allowed to view this workspace's phones")
            data["paired"] = True
            data["online"] = data["phones"][0]["online"]
            data["name"] = data["phones"][0]["name"]
        return data

    @app.get("/v1/sim-bridge")
    async def sim_bridge(request: Request, workspace=Depends(permit("dispatch"))):
        if request.state.key_device:
            raise Problem(403, "Requires a workspace key")
        settings_ = request.app.state.store.settings
        if workspace != settings_.live_workspace:
            raise Problem(403, "SIM voice is not available for this workspace")
        body = await _voice_readiness_workspace(request, workspace)
        issue = next(
            ((c["detail"] or c["label"]).strip() for c in body["checks"] if not c["ok"] and c.get("required", True)),
            "",
        )
        return {
            "available": body["ready"],
            "message": issue or "Phone registered. Use Echo to verify audio.",
            "voice_readiness": body,
        }

    async def _voice_readiness_workspace(request: Request, workspace: str):
        from . import voice_readiness

        store = request.app.state.store
        providers = request.app.state.providers
        bridge = providers.sim_sip
        if request.state.key_device or not providers.available(workspace, "sim_sip"):
            return voice_readiness.compose([
                voice_readiness._check("access", "Workspace SIM voice", False, "Requires workspace dispatch access."),
            ])
        voice_engine_issue = ""
        if bridge:
            if bridge.uncertain:
                voice_engine_issue = "A prior hangup is unconfirmed. Check HTTPPhone Voice Engine before dialing."
            elif bridge.session:
                voice_engine_issue = "The SIM bridge already has a call."
            else:
                voice_engine_issue = await bridge.registration_issue()
        handset_issue = await asyncio.to_thread(handset.sim_bridge_phone_issue, store, workspace)
        return voice_readiness.full_for_workspace(
            store.settings, workspace, voice_engine_issue, handset_issue,
        )

    @app.get("/v1/voice-readiness")
    async def voice_readiness_workspace(request: Request, workspace=Depends(permit("dispatch"))):
        if request.state.key_device:
            raise Problem(403, "Requires a workspace key")
        return await _voice_readiness_workspace(request, workspace)

    @app.get("/callbacks/whatsapp/meta")
    def verify_meta(request: Request):
        config = request.app.state.store.settings
        query = request.query_params
        if not config.meta_verify or query.get("hub.mode") != "subscribe" or not hmac.compare_digest(
                query.get("hub.verify_token", "").encode(), config.meta_verify.encode()):
            raise Problem(403, "Invalid verification token")
        return Response(query.get("hub.challenge", ""), media_type="text/plain")

    @app.post("/callbacks/whatsapp/{provider}")
    async def whatsapp_event(request: Request, provider: Literal["meta", "openwa"]):
        providers = request.app.state.providers
        config = providers.settings
        secret = config.meta_app_secret if provider == "meta" else config.openwa_hook_secret
        if not secret or not providers.available(config.live_workspace, provider):
            raise Problem(404, "Callback unavailable")
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 1048576:
                raise Problem(413, "Event exceeds size limit")
            body.extend(chunk)
        signature = request.headers.get("X-Hub-Signature-256" if provider == "meta" else "X-OpenWA-Signature", "")
        expected = "sha256=" + hmac.digest(secret.encode(), body, "sha256").hex()
        if not hmac.compare_digest(signature.encode(), expected.encode()):
            raise bad_signature(request, "Invalid WhatsApp signature")
        try:
            await whatsapp.receive(providers, provider, body)
        except httpx.HTTPError:
            raise Problem(503, "Private engine unavailable")
        except (ValueError, TypeError, KeyError, AttributeError):
            raise Problem(422, "Invalid WhatsApp event")
        return {"received": True}

    @app.get("/api/v1/connections")
    def connections(request: Request, workspace=Depends(permit("read"))):
        phones = visible_phones(request, workspace)["phones"]
        accounts = [] if request.state.key_device else [
            {"provider": p, "status": "configured"} for p in ("meta", "openwa")
            if request.app.state.providers.available(workspace, p)]
        return {"phones": phones, "whatsapp": accounts}

    @app.post("/api/v1/connections/openwa/{action}")
    async def manage_whatsapp(request: Request, action: Literal["start", "qr", "status", "logout"],
                              workspace=Depends(permit("admin"))):
        providers = request.app.state.providers
        if request.state.key_device or not providers.available(workspace, "openwa"):
            raise Problem(404, "WhatsApp connection unavailable")
        try:
            return await whatsapp.manage(providers, action)
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            raise Problem(502, "Could not reach the private WhatsApp engine")

    @app.get("/api/v1/status")
    @app.get("/v1/status")
    def status(request: Request, user=Depends(identity)):
        workspace, scope = user
        store = request.app.state.store
        providers = request.app.state.providers
        return {
            "workspace": workspace, "scope": scope,
            "key_device": getattr(request.state, "key_device", "") or "",
            "services": store.preferences(workspace),
            "providers": {**{provider: providers.available(workspace, provider)
                             for provider in ("android", "handset", "web")},
                          **{provider: True for provider in ("bluetooth", "sim_sip", "meta", "openwa")
                             if not request.state.key_device and providers.available(workspace, provider)}},
            "web_agents": list(request.app.state.web_calls.agents),
            **({"sim_agents": list(providers.sim_sip.agents)}
               if providers.available(workspace, "sim_sip") and not request.state.key_device
               and scope in {"admin", "dispatch"} else {}),
            "capabilities": {
                "web_invite": bool(store.settings.public_url) and handset.status(store, workspace)["paired"],
                "call_audio": scope in {"admin", "dispatch"} and (providers.available(workspace, "sim_sip") or (
                    bool(request.app.state.call_audio) and providers.available(workspace, "bluetooth"))),
                "dev_sim_voice": (
                    not request.state.key_device and providers.available(workspace, "sim_sip")
                ),
                "sim_bridge_handset_ready": (
                    not request.state.key_device
                    and providers.available(workspace, "sim_sip")
                    and not handset.sim_bridge_phone_issue(store, workspace)
                ),
            },
            "android_events_enabled": providers.available(workspace, "android") and bool(store.settings.android_webhook_secret),
            "limit_per_minute": store.rate_limit(workspace),
            "limit_default": store.settings.max_per_minute,
            "limit_max": MAX_LIMIT_PER_MINUTE,
            "limit_used": store.rate_usage_now(workspace),
            "phone_sms_per_minute": handset.phone_sms_per_minute(store, workspace),
            "phone_sms_ceiling": handset.SMS_PHONE_CEILING,
            "webhook_enabled": store.webhook_enabled(workspace),
            "platform_cloud": store.settings.cloud_routes_for(workspace),
            "routing_profile": (
                "handset_and_platform" if store.settings.cloud_routes_for(workspace)
                and store.settings.android
                else "handset_primary"
            ),
        }

    @app.get("/v1/lab/summary")
    def lab_summary(request: Request, user=Depends(identity)):
        workspace, scope = user
        if scope != "admin":
            raise Problem(403, "Admin access required")
        return lab.summary(request, workspace, request.app.state.store, request.app.state.providers)

    @app.post("/v1/lab/run")
    async def lab_run(request: Request, user=Depends(identity)):
        workspace, scope = user
        if scope != "admin":
            raise Problem(403, "Admin access required")
        return await lab.run_checks(request, workspace, request.app.state.store, request.app.state.providers)

    @app.get("/v1/metrics")
    def metrics(request: Request, workspace=Depends(permit("read"))):
        return {"window_seconds": 86400, "activity": request.app.state.store.metrics(workspace)}

    @app.put("/v1/settings")
    async def preferences(request: Request, payload: Preferences, workspace=Depends(permit("admin"))):
        limit = payload.limit_per_minute if "limit_per_minute" in payload.model_fields_set else KEEP
        result = await asyncio.to_thread(
            request.app.state.store.set_preferences,
            workspace, payload.sms, payload.voice, payload.whatsapp, limit, actor(request),
        )
        wake_phones(workspace)
        return result

    @app.get("/v1/webhooks")
    def get_webhook(request: Request, workspace=Depends(permit("admin"))):
        return request.app.state.store.webhook_config(workspace)

    @app.put("/v1/webhooks")
    def put_webhook(request: Request, payload: WebhookSettings, workspace=Depends(permit("admin"))):
        return request.app.state.store.set_webhook(workspace, payload.url, payload.secret, payload.enabled, actor(request))

    @app.delete("/v1/webhooks", status_code=204)
    def delete_webhook(request: Request, workspace=Depends(permit("admin"))):
        request.app.state.store.clear_webhook(workspace, actor(request))

    @app.put("/v1/handset/{device_id}/webhook")
    def put_device_webhook(request: Request, device_id: str, payload: WebhookSettings, workspace=Depends(permit("admin"))):
        request.app.state.store.set_device_webhook(
            workspace, device_id, payload.url, payload.secret, payload.enabled, actor(request))
        return request.app.state.store.webhook_config(workspace)

    @app.delete("/v1/handset/{device_id}/webhook", status_code=204)
    def delete_device_webhook(request: Request, device_id: str, workspace=Depends(permit("admin"))):
        request.app.state.store.clear_device_webhook(workspace, device_id, actor(request))

    @app.get("/v1/consent")
    def list_consent(request: Request, limit: int = Query(20, ge=1, le=100),
                     offset: int = Query(0, ge=0, le=10000), workspace=Depends(permit("admin"))):
        return request.app.state.store.consents(workspace, limit, offset)

    @app.put("/v1/consent", status_code=204)
    def consent(request: Request, payload: Consent, workspace=Depends(permit("admin"))):
        request.app.state.store.consent(workspace, payload.recipient, payload.channel, payload.evidence, actor(request))

    @app.get("/v1/audit")
    def audit_log(request: Request, limit: int = Query(50, ge=1, le=200),
                  offset: int = Query(0, ge=0, le=10000), workspace=Depends(permit("admin"))):
        """Who changed keys, settings, webhooks, consent, pairing and erasures, newest first."""
        return request.app.state.store.audit_log(workspace, limit, offset)

    @app.delete("/v1/recipients/{recipient}")
    def erase_recipient(request: Request, recipient: Annotated[str, PathParam(pattern=r"^\+?[1-9][0-9]{7,14}$")],
                        workspace=Depends(permit("admin"))):
        """Erase everything held about one phone number (messages, calls, consent, received texts)."""
        number = recipient if recipient.startswith("+") else "+" + recipient
        return request.app.state.store.erase_recipient(workspace, number, actor(request))

    @app.get("/v1/api-keys")
    def keys(request: Request, workspace=Depends(permit("admin"))):
        return request.app.state.store.keys(workspace)

    @app.post("/v1/api-keys", status_code=201)
    def add_key(request: Request, payload: Key, workspace=Depends(permit("admin"))):
        return request.app.state.store.add_key(
            workspace, payload.name, payload.scope, payload.device or "", actor(request))

    @app.put("/v1/api-keys/{key_id}")
    def update_key(request: Request, key_id: str, payload: Key, workspace=Depends(permit("admin"))):
        return request.app.state.store.update_key(
            workspace, key_id, payload.name, payload.scope, payload.device or "", actor(request))

    @app.post("/v1/api-keys/{key_id}/reveal")
    def reveal_key(request: Request, key_id: str, workspace=Depends(permit("admin"))):
        return request.app.state.store.reveal_key(workspace, key_id, actor(request))

    @app.post("/v1/api-keys/{key_id}/rotate")
    def rotate_key(request: Request, key_id: str, workspace=Depends(permit("admin"))):
        return request.app.state.store.rotate_key(workspace, key_id, actor(request))

    @app.delete("/v1/api-keys/{key_id}", status_code=204)
    def revoke_key(request: Request, key_id: str, workspace=Depends(permit("admin"))):
        request.app.state.store.revoke_key(workspace, key_id, actor(request))

    async def submit(request, workspace, channel, payload, idem):
        providers = request.app.state.providers
        device = apply_key_device(request, payload.provider, getattr(payload, "device", None))
        if device != getattr(payload, "device", None):
            payload = payload.model_copy(update={"device": device})
        if payload.provider == "handset":
            if not (await asyncio.to_thread(handset.status, request.app.state.store, workspace))["paired"]:
                raise Problem(409, "Pair an Android phone first")
        if getattr(payload, "device", None):
            if payload.provider != "handset":
                raise Problem(422, "Choose a phone only when provider is handset")
            if not await asyncio.to_thread(handset.phone_exists, request.app.state.store, workspace, payload.device):
                raise Problem(404, "Phone not found in this workspace")
        elif not providers.available(workspace, payload.provider):
            if payload.provider == "sim_sip":
                raise Problem(409, "SIM audio bridge is disabled for this workspace. Configure the private HTTPPhone Voice Engine connection and allowed test numbers, then register the phone SIP bridge.")
            raise Problem(409, "Provider is not configured for this workspace")
        if idem.startswith("campaign:"):
            raise Problem(422, "Reserved idempotency key prefix")
        if isinstance(payload, SMS):
            channel = payload.channel
            if payload.template and (channel != "whatsapp" or payload.provider != "meta" or payload.media):
                raise Problem(422, "Approved text templates require the Meta WhatsApp route")
            if payload.media:
                whatsapp.validate_image(payload.provider, payload.media)
            if channel != "whatsapp" and payload.provider in {"meta", "openwa"}:
                raise Problem(422, "This provider requires the WhatsApp channel")
            if channel == "whatsapp":
                if payload.provider not in {"handset", "meta", "openwa"}:
                    raise Problem(422, "Unsupported WhatsApp provider")
                if payload.provider == "handset" and payload.text and len(payload.text) > 1000:
                    raise Problem(422, "Phone WhatsApp messages are limited to 1000 characters")
                if payload.sim_slot:
                    raise Problem(422, "WhatsApp does not use a SIM slot")
        if channel == "voice" and payload.agent and payload.text:
            raise Problem(422, "Choose a spoken message or an AI agent")
        if payload.provider == "handset" and channel == "voice" and payload.agent:
            raise Problem(422, "Android handset dialing cannot stream SIM call audio to an AI agent. Use a browser call or the Bluetooth AI route.")
        if getattr(payload, "invite", False) and payload.provider != "web":
            raise Problem(422, "Invitations apply to web calls only")
        if payload.provider == "bluetooth" and getattr(request.state, "key_device", ""):
            raise Problem(403, "Bluetooth AI calls require a workspace dispatch key, not a phone-bound key")
        if payload.provider == "bluetooth" and (payload.text or payload.agent or payload.sim_slot):
            raise Problem(422, "Bluetooth calls use the assigned AI4Calling agent and the phone’s configured SIM")
        if payload.provider == "sim_sip":
            if getattr(request.state, "key_device", ""):
                raise Problem(403, "SIM SIP calls require a workspace dispatch key")
            if payload.text or payload.sim_slot:
                raise Problem(422, "Select an agent. The SIP companion controls the SIM slot.")
            if payload.recipient not in providers.settings.sim_sip_numbers:
                raise Problem(403, "Only configured SIM SIP test numbers can be called")
            agent = payload.agent or "echo"
            if agent not in providers.sim_sip.agents:
                raise Problem(422, "The requested SIM SIP agent is unavailable")
            payload = payload.model_copy(update={"agent": agent})
        if payload.provider == "web":
            registry = request.app.state.web_calls.agents
            if payload.text:
                raise Problem(422, "Web calls talk to an agent; spoken text is not supported")
            agent = payload.agent or voiceagents.default_agent(providers.settings)
            if agent not in registry:
                raise Problem(422, f"Unknown or unconfigured agent. Available: {', '.join(sorted(registry))}")
            payload = payload.model_copy(update={"agent": agent})
            if payload.invite and not (
                providers.settings.public_url and (await asyncio.to_thread(handset.status, request.app.state.store, workspace))["paired"]
            ):
                raise Problem(409, "Inviting by SMS needs a paired phone and HTTPPHONE_PUBLIC_URL")
        if payload.provider == "handset" and channel == "voice" and payload.text:
            raise Problem(422, "Handset dial does not support spoken text")
        if getattr(payload, "relay_fallback", False):
            if payload.provider != "handset" or channel != "voice":
                raise Problem(422, "Relay fallback applies only to handset voice calls")
            if payload.agent:
                raise Problem(422, "Relay fallback cannot use an agent. Fix the SIM bridge or use a web call.")
            sim = providers.sim_sip
            if sim and providers.available(workspace, "sim_sip"):
                issue = await sim.registration_issue()
                if not issue and not sim.uncertain:
                    raise Problem(409, "SIM bridge is available. Use provider sim_sip instead of relay fallback.")
        if payload.provider == "handset" and getattr(payload, "device", None):
            if not await asyncio.to_thread(
                handset.device_allows_channel, request.app.state.store, workspace, payload.device, channel,
            ):
                raise Problem(409, "This channel is not enabled for that phone")
        data = payload.model_dump()
        for optional in ("media", "template"):
            if data.get(optional) is None:
                data.pop(optional, None)
        job = await asyncio.to_thread(request.app.state.store.submit, workspace, channel, data, idem)
        request.app.state.wake[channel].set()
        if channel == "voice" and payload.provider == "handset":
            wake_phones(workspace)
        return job

    Idempotency = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128,
                                        pattern=r"^[A-Za-z0-9._:-]+$")]

    @app.post("/v1/messages", status_code=202)
    async def send(request: Request, payload: SMS, idem: Idempotency, workspace=Depends(permit("dispatch"))):
        """Send SMS or WhatsApp. Use channel sms|whatsapp and matching provider (default channel sms)."""
        return await submit(request, workspace, payload.channel, payload, idem)

    @app.post("/api/v1/sms/send", status_code=202)
    async def sms_send(request: Request, payload: SMS, idem: Idempotency, workspace=Depends(permit("dispatch"))):
        if payload.channel != "sms":
            raise Problem(422, "This endpoint sends SMS")
        return await send(request, payload, idem, workspace)

    @app.post("/api/v1/whatsapp/send", status_code=202)
    @app.post("/v1/whatsapp/messages", status_code=202)
    async def whatsapp_send(request: Request, payload: WhatsAppMessage, idem: Idempotency, workspace=Depends(permit("dispatch"))):
        """Alias for POST /v1/messages with channel whatsapp (same fields)."""
        body = payload.model_dump()
        if not body["text"]:
            if payload.template:
                body["text"] = payload.template.name
            else:
                raise Problem(422, "Provide message or caption text")
        return await send(request, SMS(channel="whatsapp", **body), idem, workspace)

    def join_link(request, job):
        """The one-time join link of a web call that can still be joined. Only dispatch/admin callers get it."""
        if job["provider"] != "web" or job["status"] not in {"queued", "dispatching", "provider_accepted", "ringing"}:
            return job
        base = request.app.state.store.settings.public_url or f"{'https' if uses_https(request) else request.url.scheme}://{request.headers.get('host', '')}"
        return {**job, "join_url": webcall.join_url(base, request.app.state.web_calls.token(job["id"]))}

    @app.post("/api/v1/voice/call", status_code=202)
    @app.post("/v1/calls", status_code=202)
    async def call(request: Request, payload: Call, idem: Idempotency, workspace=Depends(permit("dispatch"))):
        return join_link(request, await submit(request, workspace, "voice", payload, idem))

    @app.post("/v1/otp", status_code=202)
    async def create_otp(request: Request, payload: OTPStart, idem: Idempotency, workspace=Depends(permit("otp"))):
        if idem.startswith("campaign:"):
            raise Problem(422, "Invalid idempotency key")
        if payload.provider in {"handset", "handset_whatsapp"} and not (
            await asyncio.to_thread(handset.status, request.app.state.store, workspace)
        )["paired"]:
            raise Problem(409, "Pair an Android phone first")
        device = apply_key_device(request, payload.provider, payload.device)
        data = payload.model_dump()
        if device:
            if not await asyncio.to_thread(
                handset.phone_exists, request.app.state.store, workspace, device
            ):
                raise Problem(404, "Phone not found in this workspace")
            data["device"] = device
        result = await asyncio.to_thread(business.otp_create, request.app.state.store, workspace, data, idem)
        channel = "whatsapp" if payload.provider == "handset_whatsapp" else "sms"
        request.app.state.wake[channel].set()
        return result

    @app.get("/v1/otp/{challenge}")
    def get_otp(request: Request, challenge: str, workspace=Depends(permit("otp"))):
        with request.app.state.store.connection() as db:
            return business.otp_public(db, workspace, challenge)

    @app.post("/v1/otp/{challenge}/verify")
    def verify_otp(request: Request, challenge: str, payload: OTPVerify, workspace=Depends(permit("otp"))):
        return business.otp_verify(request.app.state.store, workspace, challenge, payload.code)

    @app.put("/v1/marketing-consent", status_code=204)
    def marketing(request: Request, payload: Marketing, workspace=Depends(permit("marketing"))):
        business.save_marketing(request.app.state.store, workspace, payload.model_dump(), actor(request))

    @app.put("/v1/marketing-opt-out", status_code=204)
    def marketing_opt_out(request: Request, payload: OptOut, workspace=Depends(permit("optout"))):
        business.save_marketing(request.app.state.store, workspace, {**payload.model_dump(), "allowed": False}, actor(request))

    @app.get("/v1/marketing-consent")
    def marketing_list(request: Request, limit: int = Query(20, ge=1, le=100),
                       offset: int = Query(0, ge=0, le=10000), workspace=Depends(permit("marketing"))):
        return business.list_marketing(request.app.state.store, workspace, limit, offset)

    @app.post("/v1/campaigns", status_code=201)
    def create_campaign(request: Request, payload: Campaign, workspace=Depends(permit("marketing"))):
        if not payload.text:
            raise Problem(422, "Campaign text is required")
        return business.campaign_create(request.app.state.store, workspace, payload.model_dump())

    @app.get("/v1/campaigns")
    def list_campaigns(request: Request, limit: int = Query(20, ge=1, le=50),
                       offset: int = Query(0, ge=0, le=10000), workspace=Depends(permit("marketing"))):
        return business.campaign_list(request.app.state.store, workspace, limit, offset)

    @app.get("/v1/campaigns/{campaign}")
    def get_campaign(request: Request, campaign: str, workspace=Depends(permit("marketing"))):
        with request.app.state.store.connection() as db:
            result = business.campaign_view(db, workspace, campaign)
            result["deliveries"] = [
                request.app.state.store.public(row) for row in db.execute(
                    "SELECT * FROM jobs WHERE workspace=? AND campaign_id=? ORDER BY not_before,id", (workspace, campaign)
                )
            ]
            return result

    @app.post("/v1/campaigns/{campaign}/launch", status_code=202)
    async def launch_campaign(request: Request, campaign: str, workspace=Depends(permit("marketing"))):
        store = request.app.state.store
        with store.connection() as db:
            record = business.campaign_row(db, workspace, campaign)
        if record["provider"] != "handset":
            raise Problem(409, "Promotional route is not configured")
        result = await asyncio.to_thread(business.campaign_launch, store, workspace, campaign)
        request.app.state.wake[record["channel"]].set()
        return result

    @app.post("/v1/campaigns/{campaign}/stop")
    def stop_campaign(request: Request, campaign: str, workspace=Depends(permit("marketing"))):
        return business.campaign_cancel(request.app.state.store, workspace, campaign)

    @app.get("/v1/handset")
    def handset_status(request: Request, workspace=Depends(permit("read"))):
        return visible_phones(request, workspace)

    @app.get("/v1/handset/activity")
    def handset_activity_log(request: Request, response: Response,
                             channel: Literal["", "sms", "voice", "whatsapp"] = "",
                             device: str | None = Query(None, pattern=PHONE_ID_PATTERN),
                             limit: int = Query(30, ge=1, le=100),
                             offset: int = Query(0, ge=0, le=10000),
                             recipient: str = Query("", max_length=16, pattern=r"^[+0-9]*$"),
                             status: str = Query("", max_length=24),
                             since: float | None = Query(None, ge=0, le=4102444800, allow_inf_nan=False),
                             until: float | None = Query(None, ge=0, le=4102444800, allow_inf_nan=False),
                             workspace=Depends(permit("read"))):
        if status and status not in ACTIVE | FINAL:
            raise Problem(422, "Unknown activity status")
        if since is not None and until is not None and since > until:
            raise Problem(422, "since must not be after until")
        bound = getattr(request.state, "key_device", "") or ""
        if bound:
            if device and device != bound:
                raise Problem(403, "This key is limited to one phone")
            device = bound
        if device and not handset.phone_exists(request.app.state.store, workspace, device):
            raise Problem(404, "Phone not found")
        store = request.app.state.store
        device_arg = device or ""
        rows = store.handset_activity(
            workspace, limit, offset, channel, device_arg, recipient, status, since, until,
        )
        response.headers["X-Total-Count"] = str(
            store.handset_activity_total(workspace, channel, device_arg, recipient, status, since, until))
        return rows

    def phone_token(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        if not credentials or len(credentials.credentials) > 128:
            raise Problem(401, "Phone credential required")
        return credentials.credentials

    @app.get("/v1/handset/voice-readiness")
    async def voice_readiness_handset(request: Request, token=Depends(phone_token)):
        from . import voice_readiness

        store = request.app.state.store
        providers = request.app.state.providers
        with store.connection() as db:
            device = handset.auth(store, db, token)
            enabled, _ = handset._pull_channels(db, store, device, None)
        dev = handset._voice_device_readiness(device) if "voice" in enabled else None
        body = voice_readiness.lightweight_for_pull(store.settings, device["workspace"], dev)
        if providers.available(device["workspace"], "sim_sip") and providers.sim_sip and "voice" in enabled:
            voice_engine = await providers.sim_sip.registration_issue()
            checks = list(body["checks"]) + [
                voice_readiness._check(
                    "voice_engine_registration", "PBX sees phone (SIP)", not bool(voice_engine), voice_engine or "Online.",
                ),
            ]
            body = voice_readiness.compose(checks)
        return body

    @app.get("/v1/handset/{device_id}")
    def handset_detail(request: Request, device_id: str, workspace=Depends(permit("read"))):
        bound = getattr(request.state, "key_device", "") or ""
        if bound and bound != device_id:
            raise Problem(403, "This key is limited to one phone")
        return handset.phone_detail(request.app.state.store, workspace, device_id)

    @app.post("/v1/handset/pairing-code")
    def handset_code(request: Request, payload: PairingCode | None = None, workspace=Depends(permit("admin"))):
        body = payload or PairingCode()
        return handset.create_pair(
            request.app.state.store, workspace, actor(request), body.sms, body.voice, body.whatsapp,
            body.webhook_url or "", body.webhook_secret or "", body.phone_label)

    @app.post("/v1/handset/{device_id}/reconnect-code")
    def handset_reconnect_code(request: Request, device_id: str = PathParam(pattern=PHONE_ID_PATTERN),
                               workspace=Depends(permit("admin"))):
        return handset.create_pair(request.app.state.store, workspace, actor(request), replacement_for=device_id)

    @app.delete("/v1/handset/pairing-code/{device_id}", status_code=204)
    def handset_cancel_code(request: Request, device_id: str = PathParam(pattern=PHONE_ID_PATTERN),
                            workspace=Depends(permit("admin"))):
        handset.cancel_pair(request.app.state.store, workspace, device_id, actor(request))

    @app.put("/v1/handset/{device_id}/channels")
    async def handset_channels(request: Request, device_id: str, payload: DeviceChannels, workspace=Depends(permit("admin"))):
        if not (payload.sms or payload.voice or payload.whatsapp):
            raise Problem(422, "Enable at least one channel on this phone")
        result = await asyncio.to_thread(
            handset.set_device_channels, request.app.state.store, workspace, device_id,
            payload.sms, payload.voice, payload.whatsapp, actor(request),
        )
        wake_phones(workspace)
        return result

    @app.delete("/v1/handset", status_code=204)
    def handset_unlink(request: Request, workspace=Depends(permit("admin"))):
        """Remove every phone in the workspace."""
        handset.unlink(request.app.state.store, workspace, actor(request))

    @app.delete("/v1/handset/{device_id}", status_code=204)
    def handset_remove(request: Request, device_id: str, workspace=Depends(permit("admin"))):
        """Remove one phone; other phones keep working."""
        handset.remove_phone(request.app.state.store, workspace, device_id, actor(request))

    @app.post("/v1/handset/pair")
    def handset_pair(request: Request, payload: PhonePair):
        # Refuse every attempt, even one with a valid code, once this address or the gateway has used up its
        # budget of failed guesses: a short numeric code is only safe if guessing is rate limited.
        request.app.state.throttle.pair_check(client_address(request))
        return handset.accept_pair(
            request.app.state.store, payload.code, payload.name, client_address(request), channels=payload.channels,
        )

    @app.post("/v1/handset/test-call", status_code=202)
    async def handset_test_call(request: Request, payload: HandsetTestCall, token=Depends(phone_token)):
        """Paired phone: queue a consenting test call without a workspace API key."""
        store = request.app.state.store

        def device_for_token():
            with store.connection() as db:
                return handset.auth(store, db, token)

        device = await asyncio.to_thread(device_for_token)
        workspace = device["workspace"]

        def voice_enabled():
            with store.connection() as db:
                return handset.enabled_channel_list(db, store, workspace, device["id"])

        enabled = await asyncio.to_thread(voice_enabled)
        if "voice" not in enabled:
            raise Problem(409, "Enable the Voice channel for this phone in the portal")
        call = Call(
            recipient=payload.recipient,
            provider=payload.provider,
            agent=payload.agent if payload.provider == "sim_sip" else "",
            device=device["id"] if payload.provider == "handset" else None,
            ttl=120,
        )
        idem = request.headers.get("idempotency-key") or f"handset-test:{device['id']}:{int(time.time())}"
        return await submit(request, workspace, "voice", call, idem)

    @app.post("/v1/handset/pull")
    async def handset_pull(request: Request, payload: PhonePull | None = None, token=Depends(phone_token)):
        store = request.app.state.store
        channels = payload.channels if payload else None
        wait_ms = payload.wait_ms if payload and channels == ["voice"] else 0
        revision = voice_revision
        bridge_ready = payload.bridge_cellular_ready if payload else None
        bridge_detail = payload.bridge_detail if payload else ""
        wa_kwargs = {}
        if payload:
            wa_kwargs = {
                "whatsapp_installed": payload.whatsapp_installed,
                "whatsapp_access_on": payload.whatsapp_access_on,
                "whatsapp_ready": payload.whatsapp_ready,
                "whatsapp_screen_available": payload.whatsapp_screen_available,
            }
        result = await asyncio.to_thread(
            handset.pull, store, token, channels, include_route=bool(wait_ms),
            bridge_cellular_ready=bridge_ready, bridge_detail=bridge_detail, **wa_kwargs,
        )
        route = result.pop("_route", None)
        waited_ms = 0
        if (route and not result["job"] and result["enabled_channels"] == ["voice"]
                and route not in waiting_calls and len(waiting_calls) < VOICE_WAITERS_MAX):
            waiting_calls[route] = wake = asyncio.Event()
            started = time.monotonic()
            try:
                # Register before rechecking so a commit during the first read cannot lose its wake.
                # Unrelated workspace changes only cause this extra read, not a premature return.
                if revision != voice_revision:
                    waited_ms = int((time.monotonic() - started) * 1000)
                    result = await asyncio.to_thread(
                        handset.pull, store, token, channels,
                        bridge_cellular_ready=bridge_ready, bridge_detail=bridge_detail, **wa_kwargs,
                    )
                if not result["job"] and result["enabled_channels"] == ["voice"]:
                    try:
                        await asyncio.wait_for(wake.wait(), timeout=max(0, wait_ms / 1000 - (time.monotonic() - started)))
                    except TimeoutError:
                        pass
                    # Subtract only server time before the final claim from Android's elapsed budget.
                    waited_ms = int((time.monotonic() - started) * 1000)
                    result = await asyncio.to_thread(
                        handset.pull, store, token, channels,
                        bridge_cellular_ready=bridge_ready, bridge_detail=bridge_detail, **wa_kwargs,
                    )
            finally:
                waiting_calls.pop(route, None)
        return {**result, "voice_wait_max_ms": VOICE_WAIT_MAX_MS, "voice_waited_ms": waited_ms}

    @app.post("/v1/handset/unpair", status_code=204)
    def handset_unpair_self(request: Request, token=Depends(phone_token)):
        """The phone removes its own pairing (the app's Reset pairing)."""
        handset.unpair_self(request.app.state.store, token, client_address(request))

    @app.post("/v1/handset/phones")
    def handset_phones(request: Request, token=Depends(phone_token)):
        """The phones in this phone's own workspace, for the app's Bridge screen."""
        return handset.roster(request.app.state.store, token)

    @app.post("/v1/handset/limit")
    def handset_limit(request: Request, payload: PhoneLimit, token=Depends(phone_token)):
        """The phone sets the same per-workspace limit the portal edits, so the two always agree."""
        return handset.set_limit(request.app.state.store, token, payload.limit_per_minute, client_address(request))

    @app.post("/v1/handset/activity")
    def handset_activity(request: Request, payload: PhoneActivity, token=Depends(phone_token)):
        """History for the phone's own Messages, Calls and WhatsApp screens, using the portal's status names."""
        if payload.status and payload.status not in ACTIVE | FINAL:
            raise Problem(422, "Unknown activity status")
        return handset.activity(request.app.state.store, token, payload.channel, payload.status, payload.recipient,
                                payload.since, payload.limit, payload.offset)

    @app.post("/v1/handset/jobs/{job_id}/result", status_code=204)
    def handset_result(request: Request, job_id: str, payload: PhoneResult, token=Depends(phone_token)):
        handset.report(request.app.state.store, token, job_id, payload.status, payload.reason)

    @app.post("/v1/handset/inbound", status_code=204)
    def handset_inbound(request: Request, payload: HandsetInbound, token=Depends(phone_token)):
        handset.inbound(request.app.state.store, token, payload.model_dump())

    @app.get("/v1/integrations/android/health")
    async def android_health(request: Request, workspace=Depends(permit("admin"))):
        providers = request.app.state.providers
        if not providers.available(workspace, "android"):
            raise Problem(409, "Android gateway is not configured")
        try:
            return await providers.android_health()
        except (httpx.HTTPError, ValueError) as error:
            raise Problem(502, "Could not check the Android gateway. Verify the connection and credentials.") from error

    @app.get("/v1/inbox")
    async def inbox(request: Request, limit: int = Query(15, ge=1, le=30), workspace=Depends(permit("admin"))):
        providers = request.app.state.providers
        if not providers.available(workspace, "android"):
            raise Problem(409, "Android gateway is not configured")
        try:
            return await providers.read_inbox(limit)
        except (httpx.HTTPError, ValueError) as error:
            raise Problem(502, "Android inbox unavailable") from error

    @app.get("/v1/inbox/events")
    def inbox_events(request: Request, response: Response, limit: int = Query(15, ge=1, le=100),
                     offset: int = Query(0, ge=0, le=10000),
                     device: str | None = Query(None, pattern=PHONE_ID_PATTERN),
                     recipient: str = Query("", max_length=16, pattern=r"^[+0-9]*$"),
                     since: float | None = Query(None, ge=0, le=4102444800, allow_inf_nan=False),
                     user=Depends(identity)):
        workspace, scope = user
        bound = getattr(request.state, "key_device", "") or ""
        if scope != "admin" and not (bound and scope in {"read", "dispatch"}):
            raise Problem(403, "Viewing received SMS requires admin access or a key bound to a phone")
        if bound:
            if device and device != bound:
                raise Problem(403, "This key is limited to one phone")
            device = bound
        store = request.app.state.store
        if device and not handset.phone_exists(store, workspace, device):
            raise Problem(404, "Phone not found")
        rows, total = store.inbound_handset(workspace, limit, offset, device or "", recipient, since)
        response.headers["X-Total-Count"] = str(total)
        return rows

    @app.post("/v1/android/events", status_code=204, include_in_schema=False)
    async def android_event(request: Request):
        store = request.app.state.store
        config = store.settings
        if not config.android or not config.android_webhook_secret:
            raise Problem(404, "Android callbacks are unavailable")
        timestamp = request.headers.get("x-timestamp", "")
        signature = request.headers.get("x-signature", "")
        if not re.fullmatch(r"[0-9]{1,12}", timestamp) or abs(time.time() - int(timestamp)) > 300:
            raise bad_signature(request, "Invalid device timestamp")
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 65536:
                raise Problem(413, "Android payload is too large")
        expected = hmac.digest(config.android_webhook_secret.encode(), body + timestamp.encode(), "sha256").hex()
        if not re.fullmatch(r"[0-9a-f]{64}", signature) or not hmac.compare_digest(expected, signature):
            raise bad_signature(request, "Invalid device signature")
        try:
            event = AndroidEvent.model_validate_json(bytes(body))
        except ValidationError as error:
            raise Problem(422, "Invalid Android event") from error
        await asyncio.to_thread(store.receive_sms, config.live_workspace, event)

    @app.get("/api/v1/activity")
    def unified_activity(request: Request,
                         limit: int = Query(20, ge=1, le=100),
                         offset: int = Query(0, ge=0, le=10000),
                         channel: Literal["", "sms", "voice", "whatsapp"] = "",
                         recipient: str = Query("", max_length=16, pattern=r"^[+0-9]*$"),
                         status: str = Query("", max_length=24),
                         provider: Literal["", "android", "plivo", "msg91", "msg91_whatsapp", "handset", "web", "bluetooth", "sim_sip", "meta", "openwa"] = "",
                         device: str | None = Query(None, pattern=PHONE_ID_PATTERN),
                         since: float | None = Query(None, ge=0, le=4102444800, allow_inf_nan=False),
                         until: float | None = Query(None, ge=0, le=4102444800, allow_inf_nan=False),
                         workspace=Depends(permit("read"))):
        if status and status not in ACTIVE | FINAL:
            raise Problem(422, "Unknown activity status")
        if since is not None and until is not None and since > until:
            raise Problem(422, "since must not be after until")
        bound = getattr(request.state, "key_device", "") or ""
        if bound:
            if device and device != bound:
                raise Problem(403, "This key is limited to one phone")
            device = bound
        store = request.app.state.store
        if device and not handset.phone_exists(store, workspace, device):
            raise Problem(404, "Phone not found")
        return store.unified_activity(
            workspace, device or "", limit, offset, channel, status, provider, recipient, since, until,
        )

    @app.get("/v1/activity/{channel}")
    def history(request: Request, response: Response, channel: Channel, limit: int = Query(20, ge=1, le=100),
                offset: int = Query(0, ge=0, le=10000),
                recipient: str = Query("", max_length=16, pattern=r"^[+0-9]*$"),
                status: str = Query("", max_length=24),
                provider: Literal["", "android", "plivo", "msg91", "msg91_whatsapp", "handset", "web", "bluetooth", "sim_sip", "meta", "openwa"] = "",
                device: str | None = Query(None, pattern=PHONE_ID_PATTERN),
                since: float | None = Query(None, ge=0, le=4102444800, allow_inf_nan=False),
                until: float | None = Query(None, ge=0, le=4102444800, allow_inf_nan=False),
                workspace=Depends(permit("read"))):
        if status and status not in ACTIVE | FINAL:
            raise Problem(422, "Unknown activity status")
        if since is not None and until is not None and since > until:
            raise Problem(422, "since must not be after until")
        bound = getattr(request.state, "key_device", "") or ""
        if bound:
            if device and device != bound:
                raise Problem(403, "This key is limited to one phone")
            device = bound
        if device and not handset.phone_exists(request.app.state.store, workspace, device):
            raise Problem(404, "Phone not found")
        store = request.app.state.store
        device_arg = device or ""
        rows = store.history(workspace, channel, limit, offset, recipient, status, provider, since, until, device_arg)
        response.headers["X-Total-Count"] = str(
            store.history_total(workspace, channel, recipient, status, provider, since, until, device_arg))
        return rows

    @app.get("/v1/activity/{channel}/{job_id}")
    def timeline(request: Request, channel: Channel, job_id: str, workspace=Depends(permit("read")), user=Depends(identity)):
        result = request.app.state.store.timeline(workspace, channel, job_id)
        if request.state.key_device and result["phone"] != request.state.key_device:
            raise Problem(404, "Activity not found")
        sim = request.app.state.providers.sim_sip
        active = sim.session if sim else None
        if (result["provider"] == "sim_sip" and user[1] in {"admin", "dispatch"} and not request.state.key_device
                and active and active.job_id == job_id):
            result["can_end"] = True
        # Read-only keys never receive the join link: it is a credential for the call.
        return join_link(request, result) if user[1] in {"admin", "dispatch"} else result

    @app.post("/v1/activity/{channel}/{job_id}/cancel", status_code=204)
    def cancel(request: Request, channel: Channel, job_id: str, workspace=Depends(permit("dispatch"))):
        store = request.app.state.store
        if request.state.key_device:
            job = store.public(store.get(job_id, workspace, channel))
            if job["phone"] != request.state.key_device:
                raise Problem(404, "Activity not found")
        store.cancel(workspace, channel, job_id)

    @app.post("/v1/calls/{job_id}/end", status_code=202)
    async def end_call(request: Request, job_id: str, workspace=Depends(permit("dispatch"))):
        job = await asyncio.to_thread(request.app.state.store.get, job_id, workspace, "voice")
        if job["provider"] == "web":
            if request.app.state.web_calls.hang_up(job_id, "Ended by API"):
                return {"status": "hangup_requested"}
            if not await asyncio.to_thread(request.app.state.store.transition, job_id, "failed", "Cancelled before the person joined"):
                raise Problem(409, "Call cannot be ended in its current state")
            return {"status": "ended"}
        sim = request.app.state.providers.sim_sip
        if job["provider"] == "sim_sip" and not request.state.key_device and sim and sim.session and sim.session.job_id == job_id:
            sim.session.end("Ended by API")
            return {"status": "hangup_requested"}
        raise Problem(409, "Call cannot be ended in its current state")

    async def live_call_relay(workspace, job_id):
        providers = app.state.providers
        if workspace != providers.settings.live_workspace:
            raise Problem(404, "Live call audio is unavailable")
        job = await asyncio.to_thread(app.state.store.get, job_id, workspace, "voice")
        relay = {"bluetooth": app.state.call_audio, "sim_sip": providers.sim_sip}.get(job["provider"])
        if not relay or job_id not in relay.calls:
            raise Problem(409, "This call has no live audio to listen to")
        return relay

    @app.get("/v1/calls/{job_id}/audio")
    async def monitor_call(request: Request, job_id: Annotated[str, PathParam(pattern=PHONE_ID_PATTERN)],
                           workspace=Depends(permit_call_audio)):
        if request.state.key_device:
            raise Problem(404, "Live call audio is unavailable")
        relay = await live_call_relay(workspace, job_id)
        return StreamingResponse(relay.listen(job_id), media_type="application/octet-stream",
                                 headers={"X-Accel-Buffering": "no"})

    @app.websocket("/v1/calls/{job_id}/media")
    async def monitor_call_media(websocket: WebSocket, job_id: Annotated[str, PathParam(pattern=PHONE_ID_PATTERN)]):
        """Dev API: same framed PCM as GET /audio; send Authorization: Bearer on the upgrade."""
        auth = websocket.headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            await websocket.close(code=4401, reason="Bearer token required")
            return
        try:
            workspace, scope, _who, device = app.state.store.authenticate_actor(auth[7:].strip())
        except Problem:
            await websocket.close(code=4403, reason="Invalid credentials")
            return
        if scope not in {"admin", "dispatch"} or device:
            await websocket.close(code=4403, reason="Scope or device not allowed")
            return
        try:
            relay = await live_call_relay(workspace, job_id)
        except Problem as error:
            await websocket.close(code=4409 if error.status == 409 else 4404, reason=error.detail[:120])
            return
        stream = relay.listen(job_id)
        if stream is None:
            await websocket.close(code=4409, reason="No listeners available")
            return
        await websocket.accept()
        try:
            async for frame in stream:
                await websocket.send_bytes(frame)
        except WebSocketDisconnect:
            pass

    root = Path(__file__).resolve().parents[2]
    dist = root / "frontend" / "dist"
    release_apk = dist / "downloads" / "HTTPPhone.apk"
    test_apk = root / "mobile/android/app/build/outputs/apk/debug/app-debug.apk"

    @app.get("/v1/android/downloads")
    def android_downloads(request: Request):
        config = request.app.state.store.settings
        return {
            "apk": "/downloads/HTTPPhone.apk" if release_apk.is_file() else None,
            "test_apk": "/downloads/HTTPPhone-debug.apk" if config.android_test_apk and test_apk.is_file() else None,
            "store": config.android_store_url or None,
        }

    @app.get("/downloads/HTTPPhone.apk", include_in_schema=False)
    def android_apk():
        if not release_apk.is_file():
            raise Problem(404, "A release APK has not been published")
        return FileResponse(release_apk, filename="HTTPPhone.apk", media_type="application/vnd.android.package-archive",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/downloads/HTTPPhone-debug.apk", include_in_schema=False)
    def android_debug_apk(request: Request):
        if not request.app.state.store.settings.android_test_apk or not test_apk.is_file():
            raise Problem(404, "A test APK is not available")
        return FileResponse(test_apk, filename="HTTPPhone-debug.apk", media_type="application/vnd.android.package-archive",
                            headers={"Cache-Control": "no-store"})

    if (dist / "index.html").is_file():
        app.mount("/assets", HashedStaticFiles(directory=dist / "assets"), name="portal-assets")

        @app.get("/", include_in_schema=False)
        def portal():
            return FileResponse(
                dist / "index.html",
                headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
            )

        for brand_file in ("favicon.png", "apple-touch-icon.png", "logo.png", "logo-light.png"):
            if (dist / brand_file).is_file():
                def brand(name=brand_file):
                    return FileResponse(dist / name, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})
                app.add_api_route(f"/{brand_file}", brand, methods=["GET"], include_in_schema=False)
        if (dist / "favicon.png").is_file():
            @app.get("/favicon.ico", include_in_schema=False)
            def favicon():
                return FileResponse(dist / "favicon.png", media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

    # Root marketing website (index.html + assets/) served at /site/.
    # Kept separate from the portal's /assets mount, which serves frontend/dist/assets.
    site_index = root / "index.html"
    site_assets = root / "assets"
    if site_index.is_file():
        site_headers = {"Cache-Control": "no-cache"}

        @app.get("/site", include_in_schema=False)
        def marketing_site_redirect():
            # Trailing slash so the page's relative assets/... URLs resolve under /site/.
            return RedirectResponse("/site/", status_code=307)

        @app.get("/site/", include_in_schema=False)
        def marketing_site():
            return FileResponse(site_index, media_type="text/html; charset=utf-8", headers=site_headers)

        if site_assets.is_dir():
            app.mount("/site/assets", StaticFiles(directory=site_assets), name="marketing-assets")

        site_pages = {"privacy.html": "text/html; charset=utf-8",
                      "README.md": "text/markdown; charset=utf-8",
                      "THIRD_PARTY_NOTICES.md": "text/plain; charset=utf-8"}
        for page_name, media in site_pages.items():
            if (root / page_name).is_file():
                def site_page(name=page_name, media_type=media):
                    return FileResponse(root / name, media_type=media_type, headers=site_headers)
                app.add_api_route(f"/site/{page_name}", site_page, methods=["GET"], include_in_schema=False)

        @app.api_route("/site/frontend/public/downloads/HTTPPhone.apk", methods=["GET", "HEAD"], include_in_schema=False)
        def marketing_site_apk():
            # The marketing page links the APK relatively so the same link works on GitHub Pages and file://.
            # Under /site/ that relative link lands here; serve the same lean release APK as /downloads/HTTPPhone.apk.
            if not release_apk.is_file():
                raise Problem(404, "A release APK has not been published")
            return FileResponse(release_apk, filename="HTTPPhone.apk", media_type="application/vnd.android.package-archive",
                                headers={"Cache-Control": "no-cache"})

        @app.get("/site/docs/{name}", include_in_schema=False)
        def marketing_doc(name: str):
            if not re.fullmatch(r"[A-Za-z0-9._-]+\.md", name) or ".." in name:
                raise Problem(404, "Not found")
            doc = root / "docs" / name
            if not doc.is_file():
                raise Problem(404, "Not found")
            return FileResponse(doc, media_type="text/markdown; charset=utf-8",
                                headers={"Cache-Control": "no-cache", "Content-Disposition": "inline"})

    return app


app = create_app()
