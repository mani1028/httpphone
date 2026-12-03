"""Stress the Android gateway app on an emulator/device against an isolated gateway, sampling app resources.

    .venv/bin/python scripts/device_stress.py --sms 300 --report /tmp/httpphone-device.json
"""

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loadtest  # noqa: E402

PKG = "com.httpphone.gateway"
ADB = [str(Path.home() / "Library/Android/sdk/platform-tools/adb"), "-s", os.environ.get("ANDROID_SERIAL", "emulator-5554")]
TICKS = 100


def adb(*args, check=False):
    out = subprocess.run([*ADB, *args], capture_output=True, text=True, timeout=60)
    return out.stdout


def shell(command):
    return adb("shell", command)


def pid():
    return shell(f"pidof {PKG}").strip().split(" ")[0]


def proc_sample():
    p = pid()
    if not p:
        return None
    stat = shell(f"cat /proc/{p}/stat").split()
    status = shell(f"cat /proc/{p}/status")
    rss = re.search(r"VmRSS:\s+(\d+)", status)
    threads = re.search(r"Threads:\s+(\d+)", status)
    fds = shell(f"run-as {PKG} ls /proc/{p}/fd 2>/dev/null | wc -l").strip()
    return {
        "t": time.time(), "pid": p, "cpu_ticks": int(stat[13]) + int(stat[14]),
        "rss_mb": int(rss.group(1)) / 1024 if rss else 0, "threads": int(threads.group(1)) if threads else 0,
        "fds": int(fds or 0),
    }


def pss_mb():
    out = shell(f"dumpsys meminfo {PKG}")
    match = re.search(r"TOTAL PSS:\s+(\d+)", out) or re.search(r"TOTAL\s+(\d+)", out)
    return round(int(match.group(1)) / 1024, 1) if match else None


def battery():
    out = shell("dumpsys battery")
    level = re.search(r"level: (\d+)", out)
    return int(level.group(1)) if level else None


def window_dialogs():
    out = shell("dumpsys window windows | grep -E 'mCurrentFocus|mFocusedApp' | head -3")
    return out.strip()


class Window:
    """Collects samples for one named phase and summarizes CPU, memory, threads, and descriptors."""

    def __init__(self, name):
        self.name, self.rows = name, []

    def sample(self):
        row = proc_sample()
        if row:
            self.rows.append(row)

    def summary(self):
        rows = self.rows
        if len(rows) < 2:
            return {"phase": self.name, "samples": len(rows), "note": "app not running"}
        wall = rows[-1]["t"] - rows[0]["t"]
        cpu = (rows[-1]["cpu_ticks"] - rows[0]["cpu_ticks"]) / TICKS / wall * 100
        return {
            "phase": self.name, "samples": len(rows), "seconds": round(wall, 1),
            "cpu_avg_pct_of_one_core": round(cpu, 1), "rss_mb_peak": round(max(r["rss_mb"] for r in rows), 1),
            "threads_peak": max(r["threads"] for r in rows), "fds_peak": max(r["fds"] for r in rows),
        }


def observe(name, seconds, every=3):
    window = Window(name)
    end = time.time() + seconds
    while time.time() < end:
        window.sample()
        time.sleep(every)
    window.sample()
    return window.summary()


def ui_nodes():
    shell("uiautomator dump /sdcard/ui.xml")
    xml = adb("shell", "cat /sdcard/ui.xml")
    nodes = []
    for match in re.finditer(r"<node [^>]*>", xml):
        node = match.group(0)
        text = re.search(r' text="([^"]*)"', node)
        cls = re.search(r' class="([^"]+)"', node)
        bounds = re.search(r' bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', node)
        if bounds:
            x1, y1, x2, y2 = map(int, bounds.groups())
            nodes.append({"text": text.group(1) if text else "", "cls": cls.group(1).split(".")[-1] if cls else "",
                          "center": ((x1 + x2) // 2, (y1 + y2) // 2)})
    return nodes


def tap(point):
    shell(f"input tap {point[0]} {point[1]}")


def tap_text(label, scroll=True):
    for _ in range(4):
        for node in ui_nodes():
            if node["text"] == label:
                tap(node["center"])
                return True
        if not scroll:
            break
        shell("input swipe 540 1700 540 800 300")
        time.sleep(0.6)
    return False


def type_into(index, text):
    fields = [n for n in ui_nodes() if n["cls"] == "EditText"]
    tap(fields[index]["center"])
    shell("input keyevent KEYCODE_MOVE_END")
    shell("input keyevent " + " ".join(["KEYCODE_DEL"] * 50))
    shell("input text '" + text + "'")
    shell("input keyevent KEYCODE_BACK")


def gateway_state(base):
    return httpx.get(base + "/v1/handset", headers=loadtest.AUTH, timeout=5).json()


def wait_online(base, timeout=60):
    began = time.time()
    while time.time() - began < timeout:
        try:
            if gateway_state(base).get("online"):
                return round(time.time() - began, 1)
        except Exception:
            pass
        time.sleep(1)
    return None


def status_counts(server, provider="handset"):
    return loadtest.db_statuses(server, provider)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sms", type=int, default=300)
    parser.add_argument("--idle", type=int, default=45)
    parser.add_argument("--report", default="/tmp/httpphone-device.json")
    args = parser.parse_args()

    server = loadtest.Server(limit=10_000_000)
    report = {"device": {"model": shell("getprop ro.product.model").strip(), "sdk": shell("getprop ro.build.version.sdk").strip(),
                         "ram_kb": shell("head -1 /proc/meminfo").strip(), "cpus": shell("nproc").strip()},
              "phases": [], "notes": []}
    try:
        port = server.port
        base = server.base
        # Reset app, grant runtime permissions, and pair via the real UI.
        shell(f"am force-stop {PKG}")
        shell(f"pm clear {PKG}")
        for perm in ("SEND_SMS", "RECEIVE_SMS", "CALL_PHONE", "READ_PHONE_STATE", "READ_PHONE_NUMBERS", "READ_CALL_LOG",
                     "POST_NOTIFICATIONS"):
            shell(f"pm grant {PKG} android.permission.{perm}")
        shell(f"dumpsys deviceidle whitelist +{PKG}")
        shell(f"cmd appops set {PKG} SCHEDULE_EXACT_ALARM allow")
        shell(f"am start -n {PKG}/.MainActivity")
        time.sleep(4)
        code = httpx.post(base + "/v1/handset/pairing-code", headers=loadtest.AUTH, timeout=5).json()["code"]
        type_into(0, f"http://10.0.2.2:{port}")
        type_into(1, code)
        report["notes"].append(f"pair tapped: {tap_text('Pair phone')}")
        time.sleep(4)
        report["notes"].append(f"start tapped: {tap_text('Start gateway')}")
        for _ in range(3):
            time.sleep(2)
            if "Battery" in window_dialogs() or "permission" in window_dialogs().lower():
                shell("input keyevent KEYCODE_BACK")
        online = wait_online(base, 60)
        report["gateway_online_after_start_s"] = online
        report["battery_start_pct"] = battery()
        if online is None:
            report["notes"].append("gateway did not come online; aborting device phases")
            return

        report["phases"].append(observe("idle_polling", args.idle))
        report["phases"][-1]["pss_mb"] = pss_mb()
        report["phases"][-1]["fg_service"] = bool(re.search("isForeground=true", shell(f"dumpsys activity services {PKG}")))

        # Consent + queue SMS jobs through the real API, then watch the phone drain them.
        recipients = [f"+91987001{n:04d}" for n in range(20)]
        for recipient in recipients:
            httpx.put(base + "/v1/consent", headers=loadtest.AUTH, timeout=5,
                      json={"recipient": recipient, "channel": "sms", "evidence": "device-stress"})
        began = time.time()
        for i in range(args.sms):
            r = httpx.post(base + "/v1/messages", headers={**loadtest.AUTH, "Idempotency-Key": f"dev-{i}"}, timeout=10,
                           json={"recipient": recipients[i % 20], "text": f"device stress {i}", "provider": "handset"})
            r.raise_for_status()
        report["queued"] = args.sms
        window = Window("sms_burst")
        sampled_pending = []
        deadline = time.time() + 300
        while time.time() < deadline:
            window.sample()
            counts = status_counts(server)
            pending = counts.get("queued", 0) + counts.get("dispatching", 0)
            sampled_pending.append((round(time.time() - began, 1), pending))
            if pending == 0:
                break
            time.sleep(3)
        elapsed = time.time() - began
        counts = status_counts(server)
        summary = window.summary()
        summary.update({"statuses": counts, "seconds_to_drain": round(elapsed, 1),
                        "sms_per_second": round(sum(counts.get(k, 0) for k in ("sent", "delivered", "failed")) / elapsed, 2),
                        "pss_mb": pss_mb(), "focus": window_dialogs(), "pending_trace": sampled_pending[::max(1, len(sampled_pending) // 8)]})
        report["phases"].append(summary)

        # Server outage and recovery.
        server.proc.send_signal(15)
        server.proc.wait(10)
        report["phases"].append(observe("server_down_30s", 30))
        report["phases"][-1]["state_note"] = "phone should show reconnecting, not crash"
        report["phases"][-1]["app_alive"] = bool(pid())
        # Restart on the same port and DB so the paired token remains valid.
        restart(server)
        report["recovery_after_server_restart_s"] = wait_online(base, 90)

        # Process death: kill -9 and expect watchdog/START_STICKY to restore the gateway.
        old = pid()
        shell(f"run-as {PKG} kill -9 {old}")
        began = time.time()
        revived = None
        while time.time() - began < 120:
            if pid() and pid() != old:
                revived = round(time.time() - began, 1)
                break
            time.sleep(1)
        report["process_kill"] = {"old_pid": old, "new_pid": pid(), "process_restart_s": revived,
                                  "gateway_online_after_kill_s": wait_online(base, 120) if revived else None}

        # Toggle churn: stop/start the gateway repeatedly from the UI.
        churn = {"cycles": 0, "failures": 0}
        shell(f"am start -n {PKG}/.MainActivity")
        time.sleep(2)
        for _ in range(5):
            stopped = tap_text("Stop gateway")
            time.sleep(1.5)
            started = tap_text("Start gateway")
            time.sleep(2)
            churn["cycles"] += 1
            if not (stopped and started):
                churn["failures"] += 1
        churn["app_alive_after"] = bool(pid())
        churn["fg_service_after"] = bool(re.search("isForeground=true", shell(f"dumpsys activity services {PKG}")))
        report["toggle_churn"] = churn
        report["battery_end_pct"] = battery()
        report["crash_log_lines"] = len([l for l in adb("logcat", "-d", "-b", "crash").splitlines() if PKG in l])
        report["fatal_in_logcat"] = len([l for l in adb("logcat", "-d", "-s", "AndroidRuntime:E").splitlines() if "FATAL" in l and PKG in l])
        shell("input keyevent KEYCODE_HOME")
    finally:
        finish(report, server, args)


def restart(server):
    env = {k: v for k, v in os.environ.items() if not k.startswith("HTTPPHONE_")}
    env.update(PYTHONPATH=str(loadtest.ROOT / "backend"), HTTPPHONE_DB=str(server.db),
               HTTPPHONE_ADMIN_KEYS=json.dumps({"load": loadtest.KEY}), HTTPPHONE_LIMIT_PER_MINUTE="10000000")
    server.proc = subprocess.Popen(
        [loadtest.PY, "-m", "uvicorn", "httpphone.main:app", "--host", "127.0.0.1", "--port", str(server.port),
         "--no-access-log"], cwd=loadtest.ROOT, env=env, stdout=server.log, stderr=subprocess.STDOUT)
    for _ in range(40):
        try:
            if httpx.get(server.base + "/health", timeout=1).status_code == 200:
                return
        except Exception:
            time.sleep(0.5)


def finish(report, server, args):
    server.stop()
    Path(args.report).write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    server.cleanup()


if __name__ == "__main__":
    main()
