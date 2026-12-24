#!/usr/bin/env python3
"""One-click local test server: deploy stack, run checks, print website IP, optional teardown.

  ./scripts/test_lab.py up              # Docker HTTPPhone Voice Engine + gateway on LAN :8000
  ./scripts/test_lab.py test            # Backend unit tests (project_guard change stage)
  ./scripts/test_lab.py up --run-tests  # up, then test, print results
  ./scripts/test_lab.py down            # Stop gateway process and HTTPPhone Voice Engine containers
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import local_stack  # noqa: E402

PID_FILE = ROOT / "data" / "local" / "test-lab.pid"
STATE_FILE = ROOT / "data" / "local" / "test-lab.json"
ADMIN_KEY = ROOT / "data" / "local" / "admin.key"
GUARD = Path("/Users/visys/.saas-engineering/project_guard.py")


def _python() -> str:
    venv = ROOT / ".venv" / "bin" / "python"
    return str(venv if venv.exists() else sys.executable)


def _http_get(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def _wait_health(base: str, seconds: float = 45.0) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            code, _ = _http_get(f"{base.rstrip('/')}/health")
            if code == 200:
                return True
        except OSError:
            pass
        time.sleep(0.4)
    return False


def _read_pid() -> int | None:
    if not PID_FILE.exists():
        return None
    try:
        return int(PID_FILE.read_text().strip())
    except ValueError:
        return None


def _is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def ensure_deps() -> None:
    venv_py = ROOT / ".venv" / "bin" / "python"
    if not venv_py.exists():
        subprocess.run([sys.executable, "-m", "venv", str(ROOT / ".venv")], cwd=ROOT, check=True)
    subprocess.run([_python(), "-m", "pip", "install", "-q", "-r", "backend/requirements.txt"], cwd=ROOT, check=True)
    if not (ROOT / "frontend/node_modules").exists():
        subprocess.run(["npm", "--prefix", "frontend", "ci"], cwd=ROOT, check=True)


def cmd_down(_: argparse.Namespace) -> int:
    pid = _read_pid()
    if pid and _is_alive(pid):
        os.kill(pid, signal.SIGTERM)
        for _ in range(30):
            if not _is_alive(pid):
                break
            time.sleep(0.2)
        if _is_alive(pid):
            os.kill(pid, signal.SIGKILL)
    PID_FILE.unlink(missing_ok=True)
    local_stack.stop_voice_engine()
    STATE_FILE.unlink(missing_ok=True)
    print("Test lab stopped (gateway process and HTTPPhone Voice Engine containers removed from this machine).")
    return 0


def cmd_test(_: argparse.Namespace) -> int:
    guard = GUARD if GUARD.is_file() else ROOT / ".engineering" / "project_guard.py"
    if not guard.is_file():
        print("SKIP: project_guard not found", file=sys.stderr)
        return 1
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "backend")
    result = subprocess.run(
        [_python(), str(guard), "run", "--stage", "change"],
        cwd=ROOT,
        env=env,
    )
    return result.returncode


def cmd_up(args: argparse.Namespace) -> int:
    ensure_deps()
    lan = local_stack.detect_lan_ip()
    if not lan and not args.host:
        print("BLOCKED: Could not detect LAN IP. Pass --host 192.168.x.x", file=sys.stderr)
        return 1
    host = args.host or lan or "127.0.0.1"
    try:
        stack = local_stack.ensure_stack_env(test_number=args.test_number, lan_ip=host if host != "127.0.0.1" else lan)
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        print("Example: ./scripts/test_lab.py up --test-number +916302853472", file=sys.stderr)
        return 1
    local_stack.apply_to_environ(stack)
    if os.environ.get("HTTPPHONE_NO_VOICE_ENGINE") == "1":
        print("Voice engine skipped (--no-voice).", flush=True)
    elif not local_stack.start_voice_engine(stack):
        print("WARNING: HTTPPhone Voice Engine did not start — SIM bridge calls need Docker Desktop running.", file=sys.stderr)
    os.environ.setdefault("HTTPPHONE_WEB_CALLS", "1")
    os.environ.setdefault("HTTPPHONE_LIVE_WORKSPACE", "local")

    if os.environ.get("HTTPPHONE_SKIP_PORTAL_BUILD") == "1" and (ROOT / "frontend/dist/index.html").is_file():
        print("Portal build is up to date - skipping.", flush=True)
    else:
        subprocess.run(["npm", "--prefix", "frontend", "run", "build"], cwd=ROOT, check=True)

    # Import run_local after stack env is applied
    import run_local  # noqa: E402

    directory = ROOT / "data" / "local"
    directory.mkdir(parents=True, exist_ok=True)
    env, key = run_local.local_environment(directory, sim_bridge=True)
    _, _, _ = run_local.setup_state(env, directory)

    pid = _read_pid()
    if pid and _is_alive(pid):
        print(f"Gateway already running (pid {pid}). Use ./scripts/test_lab.py down first.", file=sys.stderr)
        return 1

    python = _python()
    env["PYTHONPATH"] = str(ROOT / "backend")
    gateway_log = open(ROOT / "data" / "local" / "gateway.log", "ab")
    os.chmod(ROOT / "data" / "local" / "gateway.log", 0o600)
    proc = subprocess.Popen(
        [python, "-m", "uvicorn", "httpphone.main:app", "--host", host, "--port", "8000",
         "--ws-max-size", "65536", "--no-access-log"],
        cwd=ROOT,
        env=env,
        stdout=gateway_log,
        stderr=subprocess.STDOUT,
    )
    PID_FILE.write_text(str(proc.pid))
    website = f"http://{host}:8000"
    STATE_FILE.write_text(json.dumps({"website_url": website, "lan_ip": host, "pid": proc.pid}, indent=2) + "\n")

    print("\n=== HTTPPhone test lab ===\n")
    if not _wait_health(website):
        print("BLOCKED: Gateway did not become healthy in time.", file=sys.stderr)
        return cmd_down(argparse.Namespace())
    print(f"Website (open on phone or browser):  {website}")
    print(f"Sign in with admin access key in:    data/local/admin.key")
    print(f"Portal → Home → Test lab card        Run automated checks in one click")
    print(f"Teardown when finished:               ./scripts/test_lab.py down\n")

    if ADMIN_KEY.exists():
        code, body = _http_get(f"{website}/health")
        if code == 200:
            print("Health OK")
        key = ADMIN_KEY.read_text().strip()
        try:
            req = urllib.request.Request(
                f"{website}/v1/lab/run",
                data=b"{}",
                method="POST",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                report = json.loads(resp.read().decode())
            status = "PASSED" if report.get("passed") else "NEEDS ATTENTION"
            print(f"Lab checks: {status}")
            for row in report.get("checks", []):
                mark = "ok" if row.get("ok") else "!!"
                print(f"  [{mark}] {row.get('label')}: {row.get('detail')}")
        except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as exc:
            print(f"Lab API check skipped: {exc}")

    if args.run_tests:
        rc = cmd_test(args)
        if rc != 0:
            if args.teardown:
                cmd_down(args)
            return rc

    if args.teardown:
        return cmd_down(args)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    up = sub.add_parser("up", help="Start HTTPPhone Voice Engine + gateway and print website URL")
    up.add_argument("--host", metavar="IP", help="Bind address (default: detected LAN IP)")
    up.add_argument("--test-number", metavar="E.164", help="Consenting SIM test number (saved to stack.env)")
    up.add_argument("--run-tests", action="store_true", help="Run project_guard change stage after startup")
    up.add_argument("--teardown", action="store_true", help="Stop services after checks/tests")
    up.set_defaults(func=cmd_up)

    down = sub.add_parser("down", help="Stop gateway and HTTPPhone Voice Engine")
    down.set_defaults(func=cmd_down)

    test = sub.add_parser("test", help="Run automated backend quality checks")
    test.set_defaults(func=cmd_test)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())