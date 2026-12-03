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


def local_environment(directory):
    env = {name: value for name, value in os.environ.items() if not name.startswith("HTTPPHONE_")}
    env["PYTHONPATH"] = str(ROOT / "backend")
    env["HTTPPHONE_DB"] = str(directory / "httpphone.sqlite3")
    key = read_or_create_key(directory)
    env["HTTPPHONE_ADMIN_KEYS"] = json.dumps({"local": key})
    env["HTTPPHONE_DATA_KEY"] = read_or_create_data_key(directory)
    env["HTTPPHONE_ANDROID_TEST_APK"] = "1"
    if store_url := os.environ.get("HTTPPHONE_ANDROID_STORE_URL"):
        env["HTTPPHONE_ANDROID_STORE_URL"] = store_url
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
    args = parser.parse_args()
    host = args.lan or "127.0.0.1"
    os.umask(0o077)
    subprocess.run(["npm", "--prefix", "frontend", "run", "build"], cwd=ROOT, check=True)
    directory = ROOT / "data" / "local"
    directory.mkdir(parents=True, exist_ok=True)
    env, key = local_environment(directory)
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
    if args.lan:
        print("Use this address in the Android debug app on the same trusted Wi-Fi.", flush=True)
    os.chdir(ROOT)
    python = str(ROOT / ".venv" / "bin" / "python")
    os.execve(python, [python, "-m", "uvicorn", "httpphone.main:app", "--host", host,
                      "--port", "8000", "--ws-max-size", "65536", "--no-access-log"], env)


if __name__ == "__main__":
    main()
