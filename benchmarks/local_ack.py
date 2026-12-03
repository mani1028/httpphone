"""Measure local simulator acknowledgment without a network listener."""

import statistics
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from httpphone.config import Settings
from httpphone.main import create_app


def main():
    with tempfile.TemporaryDirectory() as folder:
        key = "local-benchmark-only-no-live-sending"
        settings = replace(Settings.load(), db=str(Path(folder) / "bench.sqlite3"),
                           bootstrap={"bench": key}, max_per_minute=1000, live_workspace="",
                           webhook_url="")
        headers = {"Authorization": f"Bearer {key}"}
        elapsed = []
        with TestClient(create_app(settings)) as client:
            for index in range(150):
                start = time.perf_counter()
                response = client.post(
                    "/v1/messages", headers={**headers, "Idempotency-Key": f"test-{index}"},
                    json={"provider": "simulator", "recipient": "+12025550123", "text": "Benchmark"},
                )
                elapsed.append((time.perf_counter() - start) * 1000)
                response.raise_for_status()
        p95 = statistics.quantiles(elapsed, n=100)[94]
        print(f"Sequential local ASGI simulator, n={len(elapsed)}, p50={statistics.median(elapsed):.2f} ms, p95={p95:.2f} ms")


if __name__ == "__main__":
    main()
