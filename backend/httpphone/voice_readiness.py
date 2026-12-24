"""Composite SIM voice (sim_sip) readiness with per-check diagnostics."""

from __future__ import annotations

from typing import Any

from . import handset


def _check(check_id: str, label: str, ok: bool, detail: str = "", *, required: bool = True) -> dict[str, Any]:
    return {"id": check_id, "label": label, "ok": ok, "detail": detail.strip(), "required": required}


def sim_sip_route_enabled(settings, workspace: str) -> bool:
    return (
        workspace == settings.live_workspace
        and bool(settings.sim_sip_ari_port)
        and bool(settings.sim_sip_pbx_host)
        and len(settings.sim_sip_sip_password or "") >= 16
        and bool(settings.sim_sip_numbers)
    )


def server_provision_checks(settings, workspace: str, *, route_on: bool | None = None) -> list[dict[str, Any]]:
    live = settings.live_workspace == workspace
    if route_on is None:
        route_on = sim_sip_route_enabled(settings, workspace)
    configured = bool(
        settings.sim_sip_ari_port
        and settings.sim_sip_pbx_host
        and len(settings.sim_sip_sip_password or "") >= 16
        and settings.sim_sip_numbers
    )
    checks = [
        _check(
            "live_workspace",
            "Live workspace",
            live,
            "Set HTTPPHONE_LIVE_WORKSPACE to this workspace for SIM voice." if not live else "",
        ),
        _check(
            "server_sim_route",
            "SIM voice route",
            route_on and configured,
            "Configure HTTPPHONE_SIM_SIP_* and test numbers on the gateway."
            if not (route_on and configured)
            else "",
        ),
    ]
    if route_on and configured:
        checks.append(
            _check(
                "sip_provision",
                "SIP credentials for phone",
                True,
                f"PBX {settings.sim_sip_pbx_host}:5060 as httpphone-sim",
            )
        )
    return checks


def handset_bridge_checks(device: dict | None) -> list[dict[str, Any]]:
    if device is None:
        return [
            _check("handset_online", "Phone online", False, "No handset record."),
            _check("voice_channel", "Voice enabled", False, "Enable Voice for this phone in the portal."),
        ]
    online = device.get("online")
    voice = device.get("channel_voice")
    checks = [
        _check("voice_channel", "Voice enabled", bool(voice), "Turn on Voice in portal Phones."),
        _check("handset_online", "Phone online", bool(online), "Start gateway on the phone (same network as server)."),
    ]
    if not voice:
        return checks
    ready = device.get("bridge_cellular_ready")
    detail = (device.get("bridge_detail") or "").strip()
    if ready is None:
        checks.append(
            _check(
                "privileged_bridge",
                "Built-in SIP dialer",
                False,
                detail or "Open the SIP Dialer tab in the HTTPPhone app to register two-way audio.",
            )
        )
    else:
        checks.append(
            _check(
                "privileged_bridge",
                "Call audio helper",
                bool(ready),
                detail or ("Ready." if ready else "Complete wireless debugging pairing on the phone."),
            )
        )
    return checks


def compose(checks: list[dict[str, Any]]) -> dict[str, Any]:
    required = [c for c in checks if c.get("required", True)]
    ready = all(c["ok"] for c in required)
    return {"ready": ready, "checks": checks}


def lightweight_for_pull(settings, workspace: str, device: dict | None) -> dict[str, Any]:
    checks = server_provision_checks(settings, workspace) + handset_bridge_checks(device)
    return compose(checks)


def full_for_workspace(settings, workspace: str, voice_engine_issue: str, handset_issue: str) -> dict[str, Any]:
    checks = server_provision_checks(settings, workspace)
    checks.append(
        _check(
            "voice_engine_registration",
            "PBX sees phone (SIP)",
            not bool(voice_engine_issue),
            voice_engine_issue or "Endpoint httpphone-sim is online.",
        )
    )
    if handset_issue:
        checks.append(_check("handset_bridge", "Handset bridge", False, handset_issue))
    else:
        checks.append(_check("handset_bridge", "Handset bridge", True, "Voice-enabled phone reports bridge ready."))
    return compose(checks)