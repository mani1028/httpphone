"""Count gateway transactions at idle and time signed call-state callbacks to a local fixture."""

import json
import os
import statistics
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from httpphone.config import Settings
from httpphone.main import create_app
from httpphone.store import Store


def main():
    key = "worker-benchmark-only-local-fixture"
    auth = {"Authorization": "Bearer " + key}
    number = "+12025550123"
    scans = []
    received = []
    wake = threading.Event()
    open_db = Store.connection

    def measured(store, write=False):
        scans.append(write)
        return open_db(store, write)

    def sink(request):
        assert request.url.host == "events.test"
        assert request.headers["X-Connect-Signature"].startswith("sha256=")
        received.append(time.perf_counter())
        wake.set()
        return httpx.Response(204)

    with tempfile.TemporaryDirectory() as folder:
        settings = Settings(db=str(Path(folder) / "bench.sqlite3"), bootstrap={"bench": key},
                            live_workspace="bench", cloud_workspaces=frozenset(), sms_url="", sms_user="",
                            sms_pass="", public_url="", webhook_url="https://events.test/voice",
                            webhook_secret="benchmark-webhook-local-fixture-secret", max_per_minute=100,
                            backup_hours=0)
        with patch.object(Store, "connection", measured):
            with TestClient(create_app(settings, httpx.MockTransport(sink))) as client:
                code = client.post("/v1/handset/pairing-code", headers=auth).json()["code"]
                client.post("/v1/handset/pair", json={"code": code, "name": "Fixture"}).raise_for_status()
                client.put("/v1/consent", headers=auth, json={
                    "channel": "voice", "recipient": number, "evidence": "isolated no-dial benchmark",
                }).raise_for_status()
                time.sleep(1.2)
                scans.clear()
                started_cpu = time.process_time()
                elapsed = 15
                time.sleep(elapsed)
                cpu = (time.process_time() - started_cpu) * 100 / elapsed
                entries = list(scans)
                rss = int(subprocess.check_output(
                    ["ps", "-o", "rss=", "-p", str(os.getpid())], text=True,
                ).strip()) / 1024
                latencies = []
                for index in range(9):
                    time.sleep(.07 + .083 * index)
                    wake.clear()
                    started = time.perf_counter()
                    response = client.post("/v1/calls", headers={**auth, "Idempotency-Key": f"notify-{index}"},
                                           json={"provider": "handset", "recipient": number})
                    response.raise_for_status()
                    assert wake.wait(3)
                    latencies.append((received[-1] - started) * 1000)
                print(json.dumps({
                    "idle_window_seconds": elapsed, "idle_database_connections": len(entries),
                    "idle_writer_transactions": sum(entries), "idle_one_core_pct": round(cpu, 2),
                    "idle_process_rss_mib": round(rss, 2),
                    "local_submit_to_queued_webhook_n": len(latencies),
                    "local_submit_to_queued_webhook_median_ms": round(statistics.median(latencies), 2),
                    "local_submit_to_queued_webhook_max_ms": round(max(latencies), 2),
                }, indent=2))


if __name__ == "__main__":
    main()
