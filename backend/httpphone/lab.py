"""Local test lab: one place for connectivity checks before SIM voice trials."""

from __future__ import annotations

import socket
from typing import Any

import httpx

from . import handset


def _portal_base(request) -> str:
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    if not host:
        host = request.url.netloc or "127.0.0.1:8000"
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme or "http"
    if ":" not in host and request.url.port:
        host = f"{host}:{request.url.port}"
    return f"{scheme}://{host}".rstrip("/")


def _port_open(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


async def _ari_ok(settings) -> tuple[bool, str]:
    port = settings.sim_sip_ari_port
    user = settings.sim_sip_ari_user
    password = settings.sim_sip_ari_password
    if not (port and user and password):
        return False, "SIM SIP / ARI is not configured on this gateway"
    if not _port_open("127.0.0.1", port):
        return False, f"HTTPPhone Voice Engine control port is not reachable on port {port}"
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.get(
                f"http://127.0.0.1:{port}/ari/endpoints/PJSIP/httpphone-sim",
                auth=(user, password),
            )
        if response.status_code == 200:
            return True, "HTTPPhone Voice Engine and SIM endpoint are up"
        return False, f"ARI returned HTTP {response.status_code}"
    except httpx.HTTPError as exc:
        return False, f"ARI check failed: {exc.__class__.__name__}"


def summary(request, workspace, store, providers) -> dict[str, Any]:
    settings = store.settings
    portal_url = _portal_base(request)
    lan = (settings.sim_sip_pbx_host or "").strip()
    website_ip = lan or request.url.hostname or "127.0.0.1"
    return {
        "portal_url": portal_url,
        "website_url": portal_url if not lan else f"http://{website_ip}:8000",
        "lan_ip": lan or None,
        "sim_sip_enabled": providers.available(workspace, "sim_sip"),
        "teardown_hint": "./scripts/test_lab.py down",
    }


async def run_checks(request, workspace, store, providers) -> dict[str, Any]:
    settings = store.settings
    checks: list[dict[str, Any]] = []

    checks.append({
        "id": "gateway",
        "label": "Gateway",
        "ok": True,
        "detail": "Portal and API are responding",
    })

    sim_on = providers.available(workspace, "sim_sip")
    if not sim_on:
        checks.append({
            "id": "handset_voice",
            "label": "Handset voice",
            "ok": True,
            "detail": "Use Voice in the portal with route Handset · your SIM (no SIM bridge or Test lab stack required).",
        })
        passed = all(row["ok"] for row in checks)
        base = summary(request, workspace, store, providers)
        return {**base, "passed": passed, "checks": checks}

    checks.append({
        "id": "sim_sip_config",
        "label": "SIM voice route",
        "ok": sim_on,
        "detail": "Configured for this workspace" if sim_on else "Start with ./scripts/test_lab.py up",
    })

    audio_port = settings.sim_sip_audio_port
    audio_ok = bool(audio_port and _port_open("127.0.0.1", audio_port))
    checks.append({
        "id": "audio_socket",
        "label": "Call audio socket",
        "ok": not sim_on or audio_ok,
        "detail": f"Listening on 127.0.0.1:{audio_port}" if audio_ok else "No listener (gateway may not expose sim_sip yet)",
    })

    ari_ok, ari_detail = await _ari_ok(settings)
    checks.append({
        "id": "voice_engine",
        "label": "HTTPPhone Voice Engine",
        "ok": not sim_on or ari_ok,
        "detail": ari_detail,
    })

    bridge_issue = handset.sim_bridge_phone_issue(store, workspace) if sim_on else None
    handset_ok = sim_on and bridge_issue is None
    checks.append({
        "id": "phone_bridge",
        "label": "Phone voice bridge",
        "ok": handset_ok,
        "detail": (
            "At least one paired phone reports the in-app voice bridge ready"
            if handset_ok
            else (bridge_issue or "Pair the app, enable Voice, then open Voice bridge helper")
        ),
    })

    allow = settings.sim_sip_numbers or []
    checks.append({
        "id": "test_allowlist",
        "label": "Live test numbers",
        "ok": bool(allow),
        "detail": ", ".join(allow) if allow else "Set HTTPPHONE_SIM_SIP_TEST_NUMBERS in data/local/stack.env",
    })

    passed = all(row["ok"] for row in checks)
    base = summary(request, workspace, store, providers)
    return {**base, "passed": passed, "checks": checks}