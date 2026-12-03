"""Isolated benchmark: empty handset polls and dispatch-worker checks, with no sends."""

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import statistics
import tempfile
import time

from httpphone import handset
from httpphone.config import Settings
from httpphone.store import Store


class MeasuredStore(Store):
    def __init__(self, settings):
        super().__init__(settings)
        self.writer_entries = 0
        self.connections = 0
        self.selects = 0

    @contextmanager
    def connection(self, write=False):
        self.connections += 1
        if write:
            self.writer_entries += 1
        with super().connection(write) as db:
            db.set_trace_callback(self.trace)
            yield db

    def trace(self, sql):
        if sql.lstrip().upper().startswith("SELECT"):
            self.selects += 1


def measure(store, label, work, iterations=2000):
    samples = []
    writer_start = store.writer_entries
    connection_start = store.connections
    select_start = store.selects
    for _ in range(iterations):
        start = time.perf_counter_ns()
        work()
        samples.append((time.perf_counter_ns() - start) / 1_000_000)
    quantiles = statistics.quantiles(samples, n=100)
    print(f"{label}: n={iterations}, writer transactions={store.writer_entries - writer_start}, "
          f"connections={store.connections - connection_start}, selects={store.selects - select_start}, "
          f"p50={statistics.median(samples):.3f} ms, p95={quantiles[94]:.3f} ms")


def main():
    with tempfile.TemporaryDirectory() as temp:
        settings = replace(Settings.load(), db=str(Path(temp) / "idle.sqlite3"),
                           bootstrap={"bench": "local-idle-benchmark-no-real-provider"}, max_per_minute=1000)
        store = MeasuredStore(settings)
        store.initialize()
        code = handset.create_pair(store, "bench", None)["code"]
        token = handset.accept_pair(store, code, "Benchmark", "127.0.0.1")["token"]
        handset.pull(store, token, ["sms", "voice"])  # Establish presence before measuring steady state.
        measure(store, "Idle handset", lambda: handset.pull(store, token, ["sms", "voice"]))
        measure(store, "Empty cloud SMS queue", lambda: store.claim("sms"))

        if hasattr(store, "webhooks_due"):
            measure(store, "Idle webhook tick", store.webhooks_due, 500)
        else:  # Run the same benchmark against the baseline checkout.
            measure(store, "Idle webhook tick", lambda: (store.next_delivery(), store.next_outbox()), 500)
        device_id = handset.status(store, "bench")["phones"][0]["id"]
        for index in range(25):
            store.submit("bench", "sms", {"provider": "handset", "recipient": "+12025550123",
                                          "text": "Bench only", "device": device_id, "ttl": 60}, f"job-{index}")
        def history():
            result = handset.activity(store, token, "sms", "", "", None, 25, 0)
            assert len(result["items"]) == 25
            assert all(row["detail"] == "Request accepted" for row in result["items"])
        measure(store, "Phone activity (25 rows)", history, 500)


if __name__ == "__main__":
    main()

