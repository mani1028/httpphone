"""Compare legacy 5-second idle pulls with bounded Calls-only waits. Never dials a number."""

import json
import statistics
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

from httpphone.config import Settings
from httpphone.main import create_app

KEY = "local-voice-fixture-no-live-sending"
PHONE = "+12025550123"
ARRIVALS = (0.5, 1.5, 2.5, 3.5, 4.5)


def run(mode):
    with tempfile.TemporaryDirectory() as folder:
        settings = Settings(db=str(Path(folder) / "bench.sqlite3"), bootstrap={"bench": KEY},
                            live_workspace="", cloud_workspaces=frozenset(), sms_url="", sms_user="", sms_pass="",
                            public_url="", webhook_url="", webhook_secret="", max_per_minute=120, backup_hours=0)
        with TestClient(create_app(settings)) as client, ThreadPoolExecutor(max_workers=1) as pool:
            admin = {"Authorization": "Bearer " + KEY}
            code = client.post("/v1/handset/pairing-code", headers=admin, json={
                "sms": False, "voice": True, "whatsapp": False,
            }).json()["code"]
            token = client.post("/v1/handset/pair", json={"code": code, "name": "local fixture"}).json()["token"]
            auth = {"Authorization": "Bearer " + token}
            client.put("/v1/consent", headers=admin, json={
                "channel": "voice", "recipient": PHONE, "evidence": "synthetic benchmark",
            }).raise_for_status()

            def pull(wait_ms=None):
                payload = {"channels": ["voice"]}
                if wait_ms is not None:
                    payload["wait_ms"] = wait_ms
                response = client.post("/v1/handset/pull", headers=auth, json=payload)
                response.raise_for_status()
                return response.json(), time.perf_counter()

            measurements = []
            for index, delay in enumerate(ARRIVALS):
                if mode == "legacy":
                    assert pull()[0]["job"] is None
                start = time.perf_counter()
                active = pool.submit(pull, 12000) if mode == "wait" else None
                time.sleep(delay)
                sent_at = time.perf_counter()
                response = client.post("/v1/calls", headers={**admin, "Idempotency-Key": f"call-{index}"},
                                       json={"provider": "handset", "recipient": PHONE})
                response.raise_for_status()
                if active:
                    result, observed = active.result(timeout=2)
                else:
                    time.sleep(max(0, start + 5 - time.perf_counter()))
                    result, observed = pull()
                assert result["job"]["id"] == response.json()["id"]
                measurements.append(round((observed - sent_at) * 1000, 2))
            return {"n": len(measurements), "median_ms": statistics.median(measurements),
                    "max_ms": max(measurements), "samples_ms": measurements}


if __name__ == "__main__":
    print(json.dumps({mode: run(mode) for mode in ("legacy", "wait")}, indent=2))
