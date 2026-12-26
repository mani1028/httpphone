"""Build and start the portal with an isolated, persistent local workspace."""

import argparse
import base64
import ipaddress
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NETWORKS = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
sys.path.insert(0, str(ROOT / "scripts"))
import local_stack  # noqa: E402


def private_address(raw):
    try:
        address = ipaddress.IPv4Address(raw)
    except ipaddress.AddressValueError as error:
        raise argparse.ArgumentTypeError("Enter your Mac's private IPv4 address") from error
    if not any(address in network for network in NETWORKS):
        raise argparse.ArgumentTypeError("Enter your Mac's private IPv4 address")
    return str(address)


def read_or_create_key(directory):
    path = directory / "admin.key"
    if not path.exists():
        with tempfile.NamedTemporaryFile(mode="w", dir=directory) as candidate:
            candidate.write(secrets.token_urlsafe(32) + "\n")
            candidate.flush()
            try:
                os.link(candidate.name, path)
            except FileExistsError:
                pass
    return path.read_text().strip()


def read_or_create_data_key(directory):
    """Encrypts webhook secrets and message text in the local database. Keep this file with the database."""
    path = directory / "data.key"
    if not path.exists():
        with tempfile.NamedTemporaryFile(mode="w", dir=directory) as candidate:
            candidate.write(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
            candidate.flush()
            try:
                os.link(candidate.name, path)
            except FileExistsError:
                pass
    return path.read_text().strip()


def local_environment(directory, sim_bridge=False):
    env = {name: value for name, value in os.environ.items() if not name.startswith("HTTPPHONE_")}
    env["PYTHONPATH"] = str(ROOT / "backend")
    env["HTTPPHONE_DB"] = str(directory / "httpphone.sqlite3")
    key = read_or_create_key(directory)
    env["HTTPPHONE_ADMIN_KEYS"] = json.dumps({"local": key})
    env["HTTPPHONE_DATA_KEY"] = read_or_create_data_key(directory)
    env["HTTPPHONE_ANDROID_TEST_APK"] = "1"
    # Self-hosted local mode (set by ./httpphone up): portal opens without a sign-in.
    if os.environ.get("HTTPPHONE_LOCAL_OPEN"):
        env["HTTPPHONE_LOCAL_OPEN"] = os.environ["HTTPPHONE_LOCAL_OPEN"]
    if store_url := os.environ.get("HTTPPHONE_ANDROID_STORE_URL"):
        env["HTTPPHONE_ANDROID_STORE_URL"] = store_url
    if os.environ.get("HTTPPHONE_SIP_WSS_URL") and os.environ.get("HTTPPHONE_SIP_DOMAIN"):
        env["HTTPPHONE_LIVE_WORKSPACE"] = "local"
        for name in ("HTTPPHONE_SIP_WSS_URL", "HTTPPHONE_SIP_DOMAIN"):
            env[name] = os.environ[name]
    if sim_bridge:
        required = ("HTTPPHONE_SIM_SIP_ARI_PASSWORD", "HTTPPHONE_SIM_SIP_TEST_NUMBERS")
        missing = [name for name in required if not os.environ.get(name, "").strip()]
        if missing:
            raise SystemExit("Set the SIM bridge settings before starting: " + ", ".join(missing))
        env["HTTPPHONE_LIVE_WORKSPACE"] = "local"
        defaults = {"HTTPPHONE_SIM_SIP_ARI_USER": "httpphone-sim", "HTTPPHONE_SIM_SIP_ARI_PORT": "8088",
                    "HTTPPHONE_SIM_SIP_AUDIO_PORT": "9094"}
        for name, default in defaults.items():
            env[name] = os.environ.get(name, default)
        for name in required:
            env[name] = os.environ[name]
        if os.environ.get("HTTPPHONE_SIM_AGENTS"):
            env["HTTPPHONE_SIM_AGENTS"] = os.environ["HTTPPHONE_SIM_AGENTS"]
        pbx = os.environ.get("HTTPPHONE_SIM_SIP_PBX_HOST", "").strip()
        sip_secret = os.environ.get("HTTPPHONE_SIM_SIP_SIP_PASSWORD", "").strip()
        if pbx:
            env["HTTPPHONE_SIM_SIP_PBX_HOST"] = pbx
        if sip_secret:
            env["HTTPPHONE_SIM_SIP_SIP_PASSWORD"] = sip_secret
    if os.environ.get("HTTPPHONE_OPENWA_URL") or os.environ.get("HTTPPHONE_META_PHONE_ID"):
        env["HTTPPHONE_LIVE_WORKSPACE"] = "local"
        for name in ("PUBLIC_URL", "OPENWA_URL", "OPENWA_KEY", "OPENWA_WEBHOOK_SECRET",
                     "META_PHONE_ID", "META_VERSION", "META_TOKEN", "META_VERIFY_TOKEN", "META_APP_SECRET"):
            variable = "HTTPPHONE_" + name
            if os.environ.get(variable):
                env[variable] = os.environ[variable]
    return env, key


def setup_state(env, directory):
    """("setup", code) while no account exists; ("account", username) once one does. Uses the same code as the server."""
    database = directory / "httpphone.sqlite3"
    python = str(ROOT / ".venv" / "bin" / "python")
    done = subprocess.run([python, "-m", "httpphone.admin", "--db", str(database), "setup-code"],
                          cwd=ROOT, env=env, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"Could not prepare the database: {done.stderr.strip() or done.stdout.strip()}")
    first = done.stdout.splitlines()[0] if done.stdout else ""
    if first.startswith("Setup code: "):
        return "setup", first.removeprefix("Setup code: ").strip(), database
    with sqlite3.connect(database) as db:
        row = db.execute("SELECT username FROM accounts ORDER BY created LIMIT 1").fetchone()
    return "account", row[0] if row else "", database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lan", type=private_address, metavar="MAC_IP",
                        help="bind to your Mac's private address for Android debug testing")
    parser.add_argument("--sim-bridge", action="store_true",
                        help="enable the local HTTPPhone Voice Engine SIM bridge with the configured test-number allowlist")
    parser.add_argument("--all", action="store_true",
                        help="full local stack: HTTPPhone Voice Engine (Docker), SIM bridge, web calls, LAN bind for the Android app")
    parser.add_argument("--test-number", metavar="E.164",
                        help="consenting test number for live SIM SIP (required once; saved in data/local/stack.env)")
    args = parser.parse_args()
    use_all = args.all or args.sim_bridge
    lan_ip = args.lan or (local_stack.detect_lan_ip() if (args.all or args.sim_bridge) else None)
    if args.all:
        stack = local_stack.ensure_stack_env(test_number=args.test_number, lan_ip=lan_ip)
        local_stack.apply_to_environ(stack)
        local_stack.start_voice_engine(stack)
        os.environ.setdefault("HTTPPHONE_WEB_CALLS", "1")
        os.environ.setdefault("HTTPPHONE_LIVE_WORKSPACE", "local")
    elif args.sim_bridge:
        stack = local_stack.load_stack_env()
        if not stack.get("HTTPPHONE_SIM_SIP_TEST_NUMBERS"):
            raise SystemExit(
                "Run ./scripts/start --test-number +… once, or pass --all, before using --sim-bridge alone."
            )
        if lan_ip:
            stack["HTTPPHONE_SIM_SIP_PBX_HOST"] = lan_ip
            local_stack.write_stack_env(stack)
        local_stack.apply_to_environ(stack)
        local_stack.start_voice_engine(stack)
    host = lan_ip or args.lan or "127.0.0.1"
    os.umask(0o077)
    subprocess.run(["npm", "--prefix", "frontend", "run", "build"], cwd=ROOT, check=True)
    directory = ROOT / "data" / "local"
    directory.mkdir(parents=True, exist_ok=True)
    env, key = local_environment(directory, use_all)
    state, value, database = setup_state(env, directory)
    print(f"Website             http://{host}:8000", flush=True)
    print(f"Admin access key    {key}   (use Access key on the sign-in screen)", flush=True)
    if state == "setup":
        print(f"Account setup code  {value}   (paste into Setup code to create the first account)", flush=True)
    else:
        print(f"Account             {value or 'exists'} (sign in with a password or passkey)", flush=True)
        print(f"Forgot password  .venv/bin/python -m httpphone.admin --db {database.relative_to(ROOT)} reset-password "
              f"--username {value or 'YOU'}  (run with PYTHONPATH=backend)", flush=True)
    print("Keep these startup logs private.", flush=True)
    if host == "127.0.0.1" and args.all:
        print("No LAN IP detected — use --lan YOUR_MAC_IP so the phone and SIP bridge can reach this Mac.", flush=True)
    elif args.all or args.lan:
        print("Use this address in the Android app on the same trusted Wi-Fi.", flush=True)
        if use_all and os.environ.get("HTTPPHONE_SIM_SIP_TEST_NUMBERS"):
            print(f"SIM bridge allowlist  {os.environ['HTTPPHONE_SIM_SIP_TEST_NUMBERS']}", flush=True)
        if args.all:
            print("Dev voice (SIM + API): ./scripts/test_lab.py up  — or pair the app, open Test lab, use native voice dialer.", flush=True)
            print("Full steps: docs/DEV-VOICE.md", flush=True)
    os.chdir(ROOT)
    python = str(ROOT / ".venv" / "bin" / "python")
    os.execve(python, [python, "-m", "uvicorn", "httpphone.main:app", "--host", host,
                      "--port", "8000", "--ws-max-size", "65536", "--no-access-log"], env)


if __name__ == "__main__":
    main()
