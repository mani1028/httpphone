"""Measure local call control, not carrier/AI latency. Uses no live numbers or credentials."""

import json
import os
import statistics
import subprocess
import tempfile
import time
from pathlib import Path
from uuid import UUID

import httpx
from fastapi.testclient import TestClient

from httpphone.config import Settings
from httpphone.main import create_app

NUMBER = "+12025550123"
KEY = "benchmark-key-local-fixture-only-01"
SECRET = "benchmark-bridge-fixture-only-012345"
DIALER_DELAY = .06


def summary(points):
    data = sorted(points)
    return {
        "n": len(data), "p50_ms": round(statistics.median(data), 2),
        "p95_ms": round(statistics.quantiles(data, n=20, method="inclusive")[18], 2),
    }


def wait(client, headers, job, expected, timeout=8):
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        result = client.get(f"/v1/activity/voice/{job}", headers=headers)
        result.raise_for_status()
        if result.json()["status"] == expected:
            return result.json()
        time.sleep(.02)
    raise RuntimeError(f"Call did not reach {expected}: {result.json()['status']}")


def main():
    submitted = {}
    polls = []
    headers = {"Authorization": f"Bearer {KEY}"}

    def mock(request):
        assert request.url.host == "127.0.0.1"
        if request.method == "POST":
            payload = json.loads(request.content)
            sid = str(UUID(hex=payload["job_id"]))
            submitted[sid] = time.monotonic()
            return httpx.Response(202, json={"session_id": sid, "status": "submitted"})
        sid = str(UUID(hex=request.url.path.split("/")[-1]))
        polls.append(sid)
        complete = time.monotonic() - submitted[sid] >= DIALER_DELAY
        return httpx.Response(200, json={
            "session_id": sid, "status": "completed" if complete else "submitted", "audio_connected": complete,
        })

    out = {}
    ack, dial, finalized, browser = [], [], [], []
    with tempfile.TemporaryDirectory() as folder:
        settings = Settings(
            db=str(Path(folder) / "bench.sqlite3"), bootstrap={"bench": KEY}, max_per_minute=100,
            live_workspace="bench", cloud_workspaces=frozenset(), sms_url="", sms_user="", sms_pass="",
            public_url="", webhook_url="", webhook_secret="", bluetooth_ai_port=8000,
            bluetooth_ai_secret=SECRET, backup_hours=0,
        )
        with TestClient(create_app(settings, httpx.MockTransport(mock))) as client:
            response = client.put("/v1/consent", headers=headers, json={
                "channel": "voice", "recipient": NUMBER, "evidence": "isolated simulated dialer benchmark",
            })
            response.raise_for_status()
            time.sleep(.7)
            cpu_start = time.process_time()
            for _ in range(10):
                time.sleep(1)
            out["idle_cpu_one_core_pct"] = round((time.process_time() - cpu_start) * 10, 3)
            out["idle_rss_mib"] = round(int(subprocess.check_output(
                ["ps", "-o", "rss=", "-p", str(os.getpid())], text=True,
            ).strip()) / 1024, 2)
            out["idle_bridge_rpc_count"] = len(polls)
            for index in range(12):
                start = time.monotonic()
                response = client.post("/v1/calls", headers={**headers, "Idempotency-Key": f"bridge-{index}"},
                                       json={"recipient": NUMBER, "provider": "bluetooth"})
                response.raise_for_status()
                ack.append((time.monotonic() - start) * 1000)
                job = response.json()["id"]
                wait(client, headers, job, "completed")
                simulated_dial = submitted[str(UUID(hex=job))]
                dial.append((simulated_dial - start) * 1000)
                finalized.append((time.monotonic() - simulated_dial - DIALER_DELAY) * 1000)

            for index in range(12):
                response = client.post("/v1/calls", headers={**headers, "Idempotency-Key": f"browser-{index}"},
                                       json={"recipient": NUMBER, "provider": "web", "agent": "echo"})
                response.raise_for_status()
                result = response.json()
                wait(client, headers, result["id"], "ringing")
                token = result["join_url"].split("/call/")[1]
                start = time.monotonic()
                with client.websocket_connect(f"/call/{token}/audio", headers={"Origin": "http://testserver"}) as ws:
                    assert ws.receive_json()["type"] == "ready"
                    while (item := ws.receive())["type"] == "websocket.send":
                        if item.get("bytes"):
                            browser.append((time.monotonic() - start) * 1000)
                            break
                    ws.send_json({"type": "hangup"})
                    while True:
                        frame = ws.receive()
                        if frame["type"] == "websocket.close":
                            break

                wait(client, headers, result["id"], "completed")
    out["api_ack"] = summary(ack)
    out["api_to_simulated_originate"] = summary(dial)
    out["mock_finished_to_observed"] = summary(finalized)
    out["browser_ws_join_to_first_pcm"] = summary(browser)
    out["bridge_rpc_count_all_calls"] = len(polls)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
