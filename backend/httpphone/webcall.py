"""Web calls: real-time two-way voice over HTTPS, with no telecom provider.

A web call is a voice job whose "phone" is a browser. The gateway makes a single-use link, `/call/<token>`,
and the person (or a developer testing) opens it and allows the microphone. The page then opens
`wss://…/call/<token>/audio` and audio flows both ways between the browser and a voice agent running on the
gateway (see voiceagents.py). Nothing is recorded: audio is relayed in memory and dropped.

The link is the only credential, so it is built to be one:
* token = job id + HMAC-SHA256 of it under a secret that lives in the database, so it cannot be guessed or
  forged and is not stored (the gateway recomputes it for authorized callers);
* it can be joined once, only while the call is `ringing` and before it expires; a second visitor, a refresh
  after the call began and a replay are refused;
* wrong tokens count against the address's failed-signature budget.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Request, Response, WebSocket
from fastapi.responses import FileResponse, JSONResponse

from .store import Problem
from .voiceagents import SAMPLE_RATE, CallContext, Line, agents

LOG = logging.getLogger("httpphone.voice")
security_log = logging.getLogger("httpphone.security")

PAGE = Path(__file__).resolve().parent / "webcall_page"
ASSETS = {"call.js": "text/javascript", "worklet.js": "text/javascript", "call.css": "text/css", "logo.png": "image/png"}
JOB_ID = re.compile(r"^[0-9a-f]{32}$")
MAX_FRAME_BYTES = 16 * 1024            # a browser frame is 20-100 ms of audio (about 1-5 KB)
IDLE_SECONDS = 20                       # no audio for this long ends the call
BYTES_PER_SECOND = SAMPLE_RATE * 2 * 2  # caller audio faster than 2x real time is refused (cost / flooding)
CLOSE_POLICY, CLOSE_TRY_LATER = 1008, 1013
JOINABLE_BEFORE_RING = {"queued", "dispatching", "provider_accepted"}
FINAL_STATES = {"completed", "failed", "cancelled", "expired"}


def token_for(secret: bytes, job_id: str) -> str:
    mac = hmac.digest(secret, b"web-call:" + job_id.encode(), hashlib.sha256)
    return f"{job_id}.{base64.urlsafe_b64encode(mac).decode().rstrip('=')}"


def join_url(base: str, token: str) -> str:
    return f"{base.rstrip('/')}/call/{token}"


class Session:
    """One live call: its audio line, the task running the agent, and a way to end it from the API."""

    def __init__(self, job_id: str):
        self.job_id = job_id
        self.line = Line()
        self.stop = asyncio.Event()
        self.reason = "Call ended"
        self.failed = False

    def end(self, reason: str, failed: bool = False) -> None:
        if not self.stop.is_set():
            self.reason, self.failed = reason, failed
            self.stop.set()


class WebCalls:
    """Process-wide registry of live web calls and the token secret."""

    def __init__(self, store):
        self.store = store
        self.settings = store.settings
        self.active: dict[str, Session] = {}
        self._secret: bytes | None = None
        self.agents = agents(self.settings)

    @property
    def secret(self) -> bytes:
        if self._secret is None:
            self._secret = self.store.server_secret("web-call")
        return self._secret

    def token(self, job_id: str) -> str:
        return token_for(self.secret, job_id)

    def job_id(self, token: str) -> str | None:
        """The job a token belongs to, or None. Constant-time comparison; never raises on malformed input."""
        job_id, _, _ = token.partition(".")
        if len(token) > 120 or not JOB_ID.fullmatch(job_id):
            return None
        return job_id if hmac.compare_digest(self.token(job_id), token) else None

    def hang_up(self, job_id: str, reason: str) -> bool:
        session = self.active.get(job_id)
        if session:
            session.end(reason)
        return session is not None


def same_origin(socket: WebSocket) -> bool:
    """A browser always sends Origin on a WebSocket; accept only the page this gateway served."""
    origin = socket.headers.get("origin", "")
    if not origin:
        return False
    host = urlsplit(origin).netloc.lower()
    allowed = {socket.headers.get("host", "").lower()}
    public = urlsplit(socket.app.state.store.settings.public_url).netloc.lower()
    if public:
        allowed.add(public)
    return bool(host) and host in allowed


def mount(app, client_address, uses_https):
    def calls(owner) -> WebCalls:
        return owner.app.state.web_calls

    def valid(owner, token: str) -> str:
        job_id = calls(owner).job_id(token)
        if job_id is None:
            address = client_address(owner)
            blocked = owner.app.state.throttle.signature_failed(address)
            security_log.warning("Rejected call link from %s", address)
            raise blocked or Problem(404, "This call link is not valid")
        return job_id

    def page_headers():
        return {
            "Cache-Control": "no-store",
            "Content-Security-Policy": ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                                        "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
            "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
        }

    @app.get("/call-assets/{name}", include_in_schema=False)
    def asset(name: str):
        if name not in ASSETS:
            raise Problem(404, "Not found")
        return FileResponse(PAGE / name, media_type=ASSETS[name], headers={"Cache-Control": "no-cache"})

    @app.get("/call/{token}", include_in_schema=False)
    def page(request: Request, token: str):
        valid(request, token)
        return FileResponse(PAGE / "call.html", media_type="text/html", headers=page_headers())

    @app.get("/call/{token}/state", include_in_schema=False)
    def state(request: Request, token: str):
        job_id = valid(request, token)
        job = request.app.state.store.get(job_id)
        if job["provider"] != "web":
            raise Problem(404, "This call link is not valid")
        now = time.time()
        if job["status"] in JOINABLE_BEFORE_RING or (job["status"] == "ringing" and job["expires"] > now):
            phase = "waiting"
        elif job["status"] == "answered":
            phase = "live"
        else:
            phase = "ended"
        return JSONResponse({
            "state": phase, "agent": job["agent"], "sample_rate": SAMPLE_RATE,
            "seconds_left": max(0, int(job["expires"] - now)) if phase == "waiting" else 0,
            "seconds_limit": request.app.state.store.settings.web_call_seconds,
        }, headers={"Cache-Control": "no-store"})

    @app.websocket("/call/{token}/audio")
    async def audio(socket: WebSocket, token: str):
        store = socket.app.state.store
        settings = store.settings
        registry = calls(socket)
        address = client_address(socket)
        if settings.require_https and not (uses_https(socket) or socket.url.scheme == "wss"):
            await socket.close(CLOSE_POLICY)
            return
        if not same_origin(socket) or socket.app.state.throttle.signatures.retry_after(address):
            await socket.close(CLOSE_POLICY)
            return
        job_id = registry.job_id(token)
        if job_id is None:
            socket.app.state.throttle.signature_failed(address)
            security_log.warning("Rejected call link from %s", address)
            await socket.close(CLOSE_POLICY)
            return
        await socket.accept()
        if job_id in registry.active or len(registry.active) >= settings.web_call_max:
            await socket.send_json({"type": "ended", "reason": "busy" if job_id not in registry.active else "already joined"})
            await socket.close(CLOSE_TRY_LATER)
            return
        session = registry.active[job_id] = Session(job_id)  # reserve before awaiting so the cap cannot be overshot
        try:
            job = await asyncio.to_thread(store.get, job_id)
            if job["provider"] != "web" or not await asyncio.to_thread(store.web_call_join, job_id):
                await socket.send_json({"type": "ended", "reason": "This call link is not ready yet, was already used, or has expired."})
                await socket.close(1000)
                return
            await run(socket, registry, session, job)
        except Problem:
            await socket.close(CLOSE_POLICY)
        finally:
            registry.active.pop(job_id, None)

    async def run(socket: WebSocket, registry: WebCalls, session: Session, job):
        store = registry.store
        settings = store.settings
        name = job["agent"] if job["agent"] in registry.agents else "echo"
        context = CallContext(job["id"], job["workspace"], name, settings.web_call_seconds)
        await socket.send_json({"type": "ready", "sample_rate": SAMPLE_RATE, "agent": name,
                                "seconds_limit": settings.web_call_seconds})

        async def read():
            budget = float(BYTES_PER_SECOND)  # token bucket: one second of burst, refilled at 2x real time
            stamp = time.monotonic()
            while True:
                try:
                    message = await asyncio.wait_for(socket.receive(), IDLE_SECONDS)
                except TimeoutError:
                    return session.end("No audio received; the connection went quiet")
                if message["type"] == "websocket.disconnect":
                    return session.end("The caller hung up")
                data = message.get("bytes")
                if data is not None:
                    now = time.monotonic()
                    budget = min(float(BYTES_PER_SECOND), budget + (now - stamp) * BYTES_PER_SECOND)
                    stamp = now
                    if len(data) > MAX_FRAME_BYTES:
                        return session.end("An audio frame was too large", failed=True)
                    if len(data) > budget:
                        return session.end("Audio was sent faster than real time", failed=True)
                    budget -= len(data)
                    session.line.caller_audio(data)
                elif message.get("text"):
                    try:
                        command = json.loads(message["text"])
                    except ValueError:
                        command = {}
                    if isinstance(command, dict) and command.get("type") == "hangup":
                        return session.end("The caller hung up")

        async def write():
            while (item := await session.line.outbound.get()) is not None:
                kind, value = item
                if kind == "audio":
                    for start in range(0, len(value), 9600):
                        await socket.send_bytes(value[start:start + 9600])
                elif kind == "clear":
                    await socket.send_json({"type": "clear"})
                else:
                    await socket.send_json({"type": "note", **value})

        async def converse():
            try:
                await registry.agents[name].converse(session.line, context)
                session.end("The agent ended the call")
            except Exception:  # noqa: BLE001  (an agent bug must end this call, not the gateway)
                LOG.exception("Voice agent failed on call %s", job["id"])
                session.end("The voice agent failed", failed=True)

        async def clock():
            await asyncio.sleep(settings.web_call_seconds)
            session.end("Time limit reached")

        tasks = [asyncio.create_task(task(), name=label) for label, task in
                 (("read", read), ("write", write), ("agent", converse), ("clock", clock))]
        stopper = asyncio.create_task(session.stop.wait())
        try:
            await asyncio.wait([stopper, *tasks], return_when=asyncio.FIRST_COMPLETED)
            session.end("The connection closed")
        finally:
            session.line.hang_up()
            for task in (stopper, *tasks):
                task.cancel()
            await asyncio.gather(stopper, *tasks, return_exceptions=True)
            outcome = "failed" if session.failed else "completed"
            await asyncio.to_thread(store.transition, job["id"], outcome, session.reason)
            try:
                await socket.send_json({"type": "ended", "reason": session.reason})
                await socket.close(1000)
            except (RuntimeError, OSError):
                pass  # the browser is already gone
