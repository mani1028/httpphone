"""HTTP routes for portal sign-in: first-run setup, password and passkey login, sessions and account settings.

Cookie sessions are the portal's credential. They are HttpOnly (JavaScript cannot read them), SameSite=Strict, Secure
over HTTPS, and stored server side so a restart keeps people signed in and "sign out" really revokes them. A cookie
session may change data only with its per-session CSRF token and a same-origin Origin header; Bearer API keys are not
cookie based and are unaffected.
"""

import hmac
import os
import json
import logging
from typing import Any
from urllib.parse import urlsplit

from fastapi import Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from . import accounts
from .store import Actor, Problem


def local_open_enabled() -> bool:
    """Self-hosted local mode: ./httpphone up sets HTTPPHONE_LOCAL_OPEN=1 so the portal on this
    computer or LAN opens straight into the workspace without a sign-in. Off unless explicitly enabled,
    so public deployments and the test suite keep the normal sign-in."""
    return os.environ.get("HTTPPHONE_LOCAL_OPEN", "").strip().lower() in {"1", "true", "yes", "on"}


def cross_site_browser_request(request: Request) -> bool:
    """True when a browser says the request came from another site (blocks other websites from driving a local-open gateway)."""
    if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
        return True
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host", ""):
        return True
    return False


def main_local_open(request: Request) -> bool:
    return local_open_enabled() and not cross_site_browser_request(request)

security_log = logging.getLogger("httpphone.security")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
MAX_CREDENTIAL_BYTES = 20_000


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Setup(Body):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256, json_schema_extra={"format": "password"})
    setup_code: str = Field(min_length=1, max_length=64)
    workspace: str | None = Field(default=None, max_length=63)


class Login(Body):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class NewAccount(Body):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class PasswordChange(Body):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class PasskeyEnvelope(BaseModel):
    """A WebAuthn response from the browser plus our challenge id; the credential fields are validated by the library."""
    model_config = ConfigDict(extra="allow")
    challenge_id: str = Field(min_length=1, max_length=64)
    name: str = Field(default="", max_length=60)


def cookie_name(secure: bool) -> str:
    return "__Host-hp_session" if secure else "hp_session"


def session_from_request(request: Request, uses_https, check_csrf=True):
    """The live cookie session for this request, or None. Unsafe methods must also pass the CSRF checks."""
    store = request.app.state.store
    token = request.cookies.get(cookie_name(uses_https(request)))
    session = accounts.read_session(store, token) if token else None
    if session and check_csrf and request.method not in SAFE_METHODS:
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host", ""):
            raise Problem(403, "Cross-site request refused")
        if not hmac.compare_digest(request.headers.get("x-csrf-token", ""), session["csrf"]):
            raise Problem(403, "Your session check failed. Reload the page.")
    return session


def mount(app, client_address, uses_https, permit):
    def store_of(request):
        return request.app.state.store

    def who(request, username) -> Actor:
        return Actor(f"user:{username}", client_address(request))

    def origin_ok(request):
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host", ""):
            raise Problem(403, "Cross-site request refused")

    def relying_party(request):
        """(rp id, expected origin). A configured public URL wins; otherwise the address the browser used."""
        public = store_of(request).settings.public_url
        if public:
            parts = urlsplit(public)
            return parts.hostname or "", f"{parts.scheme}://{parts.netloc}"
        host = request.headers.get("host", "")
        scheme = "https" if uses_https(request) else "http"
        hostname = urlsplit(f"{scheme}://{host}").hostname or ""
        return hostname, f"{scheme}://{host}"

    def session_required(request: Request):
        session = session_from_request(request, uses_https)
        if not session:
            raise Problem(401, "Sign in required")
        request.state.actor = f"user:{session['username']}"
        return session

    def open_session(request, response, account, method):
        token, csrf = accounts.start_session(
            store_of(request), account, method, client_address(request), request.headers.get("user-agent", ""))
        response.set_cookie(
            cookie_name(uses_https(request)), token, max_age=accounts.SESSION_MAX_SECONDS, httponly=True,
            samesite="strict", secure=uses_https(request), path="/")
        return {"username": account["username"], "workspace": account["workspace"], "csrf": csrf, "method": method}

    def credential_of(payload: PasskeyEnvelope) -> dict[str, Any]:
        data = payload.model_dump()
        data.pop("name", None)
        if len(json.dumps(data)) > MAX_CREDENTIAL_BYTES:
            raise Problem(413, "Passkey response is too large")
        return data

    # -- state and setup ---------------------------------------------------------------------------------
    @app.get("/v1/auth/state")
    def state(request: Request):
        """What the sign-in screen needs: is this a brand new server, are passkeys available, is a session live."""
        store = store_of(request)
        session = session_from_request(request, uses_https)
        return {
            "local_open": main_local_open(request),
            "setup_required": accounts.setup_needed(store),
            "passkeys": accounts.passkeys_exist(store),
            "session": ({"username": session["username"], "workspace": session["workspace"], "csrf": session["csrf"],
                         "method": session["method"]} if session else None),
        }

    @app.post("/v1/auth/setup")
    def setup(request: Request, response: Response, payload: Setup):
        """Create the first account. Needs the one-time code that only someone with access to the server can read."""
        store = store_of(request)
        origin_ok(request)
        throttle = request.app.state.throttle
        throttle.setup_check(client_address(request))
        if not accounts.setup_needed(store):
            raise Problem(409, "This server already has an account. Sign in instead.")
        if not accounts.same_secret(accounts.read_setup_code(store), payload.setup_code):
            throttle.setup_failed()
            security_log.warning("Wrong setup code from %s", client_address(request))
            raise Problem(401, "That setup code is not correct. Find it on the server (see the setup instructions).")
        workspace = payload.workspace or accounts.default_workspace(store)
        account = accounts.create_account(store, workspace, payload.username, payload.password, who(request, "setup"))
        accounts.ensure_setup_code(store)  # an account exists now: removes the file
        return open_session(request, response, account, "password")

    # -- password sign-in --------------------------------------------------------------------------------
    @app.post("/v1/auth/login")
    def login(request: Request, response: Response, payload: Login):
        store = store_of(request)
        origin_ok(request)
        throttle = request.app.state.throttle
        throttle.login_check(client_address(request), payload.username)
        try:
            account = accounts.verify_login(store, payload.username, payload.password)
        except Problem as error:
            if error.status == 401:
                throttle.login_failed(payload.username)
                security_log.warning("Failed sign-in for %s from %s", payload.username[:40], client_address(request))
            raise
        return open_session(request, response, account, "password")

    @app.post("/v1/auth/logout", status_code=204)
    def logout(request: Request, response: Response):
        session = session_from_request(request, uses_https)
        if session:
            accounts.end_session(store_of(request), request.cookies.get(cookie_name(uses_https(request))))
        response.delete_cookie(cookie_name(uses_https(request)), path="/", samesite="strict",
                               secure=uses_https(request), httponly=True)

    @app.get("/v1/auth/account")
    def account(request: Request, session=Depends(session_required)):
        store = store_of(request)
        return {
            "username": session["username"], "workspace": session["workspace"], "method": session["method"],
            "passkeys": accounts.passkey_list(store, session["account_id"]),
            "sessions": [
                {"method": item["method"], "created": item["created"], "last_seen": item["last_seen"],
                 "address": item["address"], "agent": item["agent"], "current": item["current"]}
                for item in accounts.sessions_for(store, session["account_id"], session["id_hash"])],
        }

    @app.post("/v1/auth/account", status_code=201)
    def create_account(request: Request, payload: NewAccount, workspace=Depends(permit("admin"))):
        """Give a workspace that so far uses an access key its own username and password."""
        store = store_of(request)
        created = accounts.create_account(store, workspace, payload.username, payload.password,
                                          Actor(getattr(request.state, "actor", "key"), client_address(request)))
        accounts.ensure_setup_code(store)
        return {"username": created["username"], "workspace": created["workspace"]}

    @app.put("/v1/auth/password", status_code=204)
    def password(request: Request, payload: PasswordChange, session=Depends(session_required)):
        throttle = request.app.state.throttle
        throttle.login_check(client_address(request), session["username"])
        try:
            accounts.change_password(store_of(request), session["account_id"], payload.current_password,
                                     payload.new_password, session["id_hash"], who(request, session["username"]))
        except Problem as error:
            if error.status == 403:
                throttle.login_failed(session["username"])
            raise

    @app.post("/v1/auth/sessions/revoke-others")
    def revoke_others(request: Request, session=Depends(session_required)):
        count = accounts.end_other_sessions(store_of(request), session["account_id"], session["id_hash"],
                                            session["workspace"], who(request, session["username"]))
        return {"revoked": count}

    # -- passkeys ----------------------------------------------------------------------------------------
    @app.post("/v1/auth/passkeys/options")
    def passkey_registration_options(request: Request, session=Depends(session_required)):
        rp_id, _ = relying_party(request)
        return accounts.registration_options(store_of(request), request.app.state.challenges, session, rp_id, "HTTPPhone")

    @app.post("/v1/auth/passkeys", status_code=201)
    def passkey_register(request: Request, payload: PasskeyEnvelope, session=Depends(session_required)):
        rp_id, origin = relying_party(request)
        return accounts.register_passkey(
            store_of(request), request.app.state.challenges, session, credential_of(payload), payload.name, rp_id,
            origin, who(request, session["username"]))

    @app.delete("/v1/auth/passkeys/{key_id}", status_code=204)
    def passkey_delete(request: Request, key_id: str, session=Depends(session_required)):
        accounts.delete_passkey(store_of(request), session, key_id[:64], who(request, session["username"]))

    @app.post("/v1/auth/passkey/options")
    def passkey_login_options(request: Request):
        origin_ok(request)
        rp_id, _ = relying_party(request)
        return accounts.authentication_options(request.app.state.challenges, rp_id)

    @app.post("/v1/auth/passkey/login")
    def passkey_login(request: Request, response: Response, payload: PasskeyEnvelope):
        origin_ok(request)
        rp_id, origin = relying_party(request)
        throttle = request.app.state.throttle
        throttle.address_check(client_address(request))
        account = accounts.verify_passkey_login(
            store_of(request), request.app.state.challenges, credential_of(payload), rp_id, origin)
        return open_session(request, response, account, "passkey")
