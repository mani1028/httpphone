"""Load, stress, spike, soak, and abuse tests for the HTTPPhone gateway with resource sampling.

Starts isolated gateway processes (temporary DB, known key) so the developer's data is never touched.

    .venv/bin/python scripts/loadtest.py --report /tmp/httpphone-loadtest.json
"""

import argparse
import asyncio
import json
import os
import secrets
import shutil
import signal
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

import json as jsonlib

import httpx

ROOT = Path(__file__).resolve().parent.parent
PY = str(ROOT / ".venv" / "bin" / "python")
KEY = "loadtest-admin-key-" + secrets.token_hex(16)
AUTH = {"Authorization": f"Bearer {KEY}"}
TERMINAL = {"delivered", "failed", "expired", "cancelled", "unknown", "completed", "sent"}


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def pct(values, q):
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * q))]


class Server:
    def __init__(self, limit):
        self.dir = tempfile.mkdtemp(prefix="ai4c-load-")
        self.port = free_port()
        self.limit = limit
        self.base = f"http://127.0.0.1:{self.port}"
        env = {k: v for k, v in os.environ.items() if not k.startswith("HTTPPHONE_")}
        env.update(
            PYTHONPATH=str(ROOT / "backend"),
            HTTPPHONE_DB=str(Path(self.dir) / "load.sqlite3"),
            HTTPPHONE_ADMIN_KEYS=json.dumps({"load": KEY}),
            HTTPPHONE_LIMIT_PER_MINUTE=str(limit),
        )
        self.log = open(Path(self.dir) / "server.log", "w")
        self.proc = subprocess.Popen(
            [PY, "-m", "uvicorn", "httpphone.main:app", "--host", "127.0.0.1", "--port", str(self.port),
             "--no-access-log", "--backlog", "4096"],
            cwd=ROOT, env=env, stdout=self.log, stderr=subprocess.STDOUT,
        )
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                if httpx.get(self.base + "/health", timeout=1).status_code == 200:
                    return
            except Exception:
                time.sleep(0.2)
        raise RuntimeError("gateway did not start")

    @property
    def db(self):
        return Path(self.dir) / "load.sqlite3"

    def alive(self):
        return self.proc.poll() is None

    def stop(self):
        if self.alive():
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(8)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.log.close()

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class Sampler(threading.Thread):
    """Samples RSS, CPU%, threads, and open FDs for the gateway process via ps/lsof."""

    def __init__(self, pid, db):
        super().__init__(daemon=True)
        self.pid, self.db = pid, db
        self.phase = "idle"
        self.rows = []
        self.stop_flag = threading.Event()

    def sample(self):
        out = subprocess.run(["ps", "-o", "rss=,%cpu=,vsz=", "-p", str(self.pid)],
                             capture_output=True, text=True).stdout.split()
        if len(out) < 3:
            return None
        threads = len(subprocess.run(["ps", "-M", "-p", str(self.pid)], capture_output=True,
                                     text=True).stdout.splitlines()) - 2
        fds = len(subprocess.run(["lsof", "-n", "-P", "-p", str(self.pid)], capture_output=True,
                                 text=True).stdout.splitlines()) - 1
        size = 0
        for path in self.db.parent.glob(self.db.name + "*"):
            try:
                size += path.stat().st_size
            except FileNotFoundError:
                pass
        return {
            "t": time.time(), "phase": self.phase, "rss_mb": int(out[0]) / 1024, "cpu": float(out[1]),
            "vsz_mb": int(out[2]) / 1024, "threads": max(threads, 0), "fds": max(fds, 0), "db_mb": size / 1048576,
        }

    def run(self):
        while not self.stop_flag.is_set():
            row = self.sample()
            if row:
                self.rows.append(row)
            self.stop_flag.wait(1.0)

    def summary(self):
        phases = {}
        for row in self.rows:
            phases.setdefault(row["phase"], []).append(row)
        result = {}
        for phase, rows in phases.items():
            result[phase] = {
                "samples": len(rows),
                "rss_mb_peak": round(max(r["rss_mb"] for r in rows), 1),
                "rss_mb_end": round(rows[-1]["rss_mb"], 1),
                "cpu_avg": round(statistics.mean(r["cpu"] for r in rows), 1),
                "cpu_peak": round(max(r["cpu"] for r in rows), 1),
                "threads_peak": max(r["threads"] for r in rows),
                "fds_peak": max(r["fds"] for r in rows),
                "db_mb_end": round(rows[-1]["db_mb"], 2),
            }
        return result


class Stats:
    def __init__(self):
        self.lat = []
        self.codes = Counter()
        self.errors = Counter()
        self.start = time.perf_counter()
        self.end = None

    def record(self, code, seconds):
        self.codes[code] += 1
        self.lat.append(seconds * 1000)

    def error(self, name):
        self.errors[name] += 1

    def finish(self):
        self.end = time.perf_counter()
        elapsed = self.end - self.start
        total = len(self.lat) + sum(self.errors.values())
        return {
            "requests": total, "seconds": round(elapsed, 2), "rps": round(len(self.lat) / elapsed, 1),
            "p50_ms": round(pct(self.lat, 0.50), 1), "p95_ms": round(pct(self.lat, 0.95), 1),
            "p99_ms": round(pct(self.lat, 0.99), 1), "max_ms": round(max(self.lat or [0]), 1),
            "codes": dict(self.codes), "client_errors": dict(self.errors),
        }


class RawResponse:
    def __init__(self, status, body):
        self.status_code = status
        self.content = body

    def json(self):
        return json.loads(self.content)


class RawPool:
    """Minimal keep-alive HTTP/1.1 client; httpx saturates a single core long before the gateway does."""

    def __init__(self, base, size, timeout=30):
        host, port = base.removeprefix("http://").split(":")
        self.host, self.port, self.size, self.timeout = host, int(port), size, timeout
        self.idle = []
        self.open = 0
        self.slots = asyncio.Semaphore(size)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        for _, writer in self.idle:
            writer.close()

    async def _connect(self):
        return await asyncio.wait_for(asyncio.open_connection(self.host, self.port), self.timeout)

    async def request(self, method, path, headers=None, json=None, content=None):
        body = content if content is not None else (jsonlib.dumps(json).encode() if json is not None else b"")
        head = [f"{method} {path} HTTP/1.1", f"Host: {self.host}", f"Content-Length: {len(body)}"]
        merged = dict(headers or {})
        if json is not None and "Content-Type" not in merged:
            merged["Content-Type"] = "application/json"
        head += [f"{key}: {value}" for key, value in merged.items()]
        payload = ("\r\n".join(head) + "\r\n\r\n").encode() + body
        async with self.slots:
            for attempt in (0, 1):
                reader, writer = self.idle.pop() if self.idle else await self._connect()
                try:
                    writer.write(payload)
                    await asyncio.wait_for(writer.drain(), self.timeout)
                    raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), self.timeout)
                    lines = raw.decode("latin-1").split("\r\n")
                    status = int(lines[0].split()[1])
                    fields = {k.lower(): v.strip() for k, v in (l.split(":", 1) for l in lines[1:] if ":" in l)}
                    length = int(fields.get("content-length", "0"))
                    data = await asyncio.wait_for(reader.readexactly(length), self.timeout) if length else b""
                    if fields.get("connection", "").lower() == "close":
                        writer.close()
                    else:
                        self.idle.append((reader, writer))
                    return RawResponse(status, data)
                except (asyncio.IncompleteReadError, ConnectionError, OSError):
                    writer.close()
                    if attempt:
                        raise
        raise ConnectionError("unreachable")

    def get(self, path, headers=None):
        return self.request("GET", path, headers)

    def post(self, path, headers=None, json=None):
        return self.request("POST", path, headers, json)

    def put(self, path, headers=None, json=None):
        return self.request("PUT", path, headers, json)


def client(base, concurrency, timeout=30):
    return RawPool(base, concurrency, timeout)


async def call(http, stats, method, path, **kwargs):
    began = time.perf_counter()
    try:
        response = await http.request(method, path, **kwargs)
        stats.record(response.status_code, time.perf_counter() - began)
        return response
    except Exception as error:
        stats.error(type(error).__name__)


async def timed(concurrency, seconds, factory, base):
    stats = Stats()
    deadline = time.perf_counter() + seconds
    async with client(base, concurrency) as http:
        async def worker(index):
            counter = 0
            while time.perf_counter() < deadline:
                counter += 1
                method, path, kwargs = factory(index, counter)
                await call(http, stats, method, path, **kwargs)
        await asyncio.gather(*(worker(i) for i in range(concurrency)))
    return stats.finish()


async def counted(concurrency, total, factory, base):
    stats = Stats()
    queue = asyncio.Queue()
    for i in range(total):
        queue.put_nowait(i)
    async with client(base, concurrency) as http:
        async def worker():
            while True:
                try:
                    i = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                method, path, kwargs = factory(i)
                await call(http, stats, method, path, **kwargs)
        await asyncio.gather(*(worker() for _ in range(concurrency)))
    return stats.finish()


def sms_body(i, recipient=None, provider="simulator"):
    return {"recipient": recipient or f"+9198{i % 100000000:08d}", "text": f"load {i}", "provider": provider}


def send(prefix, provider="simulator", recipient=None):
    def factory(i):
        headers = {**AUTH, "Idempotency-Key": f"{prefix}-{i}"}
        return "POST", "/v1/messages", {"json": sms_body(i, recipient, provider), "headers": headers}
    return factory


def read(path):
    return lambda i, n=0: ("GET", path, {"headers": AUTH})


def db_statuses(server, provider=None):
    con = sqlite3.connect(f"file:{server.db}?mode=ro", uri=True, timeout=10)
    try:
        sql, args = "SELECT status,count(*) FROM jobs", ()
        if provider:
            sql, args = sql + " WHERE provider=?", (provider,)
        return dict(con.execute(sql + " GROUP BY status", args).fetchall())
    finally:
        con.close()


async def drain_db(server, provider, timeout):
    """Poll the job table until nothing is queued/dispatching; report sustained completion rate."""
    began = time.time()
    start = db_statuses(server, provider)
    done_at_start = sum(v for k, v in start.items() if k in TERMINAL)
    current = start
    while time.time() - began < timeout:
        current = db_statuses(server, provider)
        if not current.get("queued") and not current.get("dispatching"):
            break
        await asyncio.sleep(2)
    elapsed = time.time() - began
    finished = sum(v for k, v in current.items() if k in TERMINAL) - done_at_start
    return {"statuses": current, "pending": current.get("queued", 0) + current.get("dispatching", 0),
            "drain_seconds": round(elapsed, 1), "jobs_completed_in_window": finished,
            "jobs_per_second": round(finished / max(elapsed, 0.001), 1)}


async def run(args):
    report = {"host": {"cpus": os.cpu_count()}, "scenarios": {}}
    server = Server(limit=10_000_000)
    sampler = Sampler(server.proc.pid, server.db)
    sampler.start()
    results = report["scenarios"]

    def phase(name):
        sampler.phase = name
        print(f"\n== {name}", flush=True)

    def show(name, data):
        results[name] = data
        print(json.dumps(data), flush=True)

    try:
        # S0 idle baseline
        phase("idle_baseline")
        await asyncio.sleep(3)

        # S1 read ramp
        for concurrency in (1, 10, 50, 100, 250, 500):
            name = f"read_status_c{concurrency}"
            phase(name)
            show(name, await timed(concurrency, args.seconds, read("/v1/status"), server.base))
        phase("read_metrics_c50")
        show("read_metrics_c50", await timed(50, args.seconds, read("/v1/metrics"), server.base))

        # S2 unauthenticated flood
        phase("unauth_flood_c200")
        show("unauth_flood_c200", await timed(
            200, args.seconds, lambda i, n: ("GET", "/v1/status", {"headers": {"Authorization": "Bearer nope"}}),
            server.base))

        # S3 SMS dispatch ramp (simulator)
        sent_ids = []
        for concurrency, total in ((10, 1000), (50, 3000), (100, 5000), (250, 5000)):
            name = f"dispatch_sms_c{concurrency}"
            phase(name)
            stats = Stats()
            async with client(server.base, concurrency) as http:
                queue = asyncio.Queue()
                for i in range(total):
                    queue.put_nowait(i)

                async def worker():
                    while True:
                        try:
                            i = queue.get_nowait()
                        except asyncio.QueueEmpty:
                            return
                        response = await call(http, stats, "POST", "/v1/messages",
                                              json=sms_body(i), headers={**AUTH, "Idempotency-Key": f"{name}-{i}"})
                        if response is not None and response.status_code == 202:
                            sent_ids.append(response.json()["id"])
                await asyncio.gather(*(worker() for _ in range(concurrency)))
            data = stats.finish()
            show(name, data)
        phase("dispatch_drain")
        show("dispatch_drain", await drain_db(server, "simulator", args.drain_timeout))

        # S4 idempotency race
        phase("idempotency_race")
        key = "race-" + secrets.token_hex(6)
        stats = Stats()
        async with client(server.base, 300) as http:
            responses = await asyncio.gather(*(
                call(http, stats, "POST", "/v1/messages", json=sms_body(7),
                     headers={**AUTH, "Idempotency-Key": key}) for _ in range(300)))
        ids = {r.json()["id"] for r in responses if r is not None and r.status_code == 202}
        show("idempotency_race", {**stats.finish(), "unique_jobs_created": len(ids), "expected_unique": 1})

        # S5 payload abuse
        phase("payload_abuse")
        abuse = {}
        async with client(server.base, 20) as http:
            async def code(label, **kwargs):
                began = time.perf_counter()
                try:
                    response = await http.request(kwargs.pop("method", "POST"), kwargs.pop("path", "/v1/messages"),
                                                  **kwargs)
                    abuse[label] = {"status": response.status_code, "ms": round((time.perf_counter() - began) * 1000, 1)}
                except Exception as error:
                    abuse[label] = {"error": type(error).__name__}
            good = {**AUTH, "Idempotency-Key": "abuse-1"}
            await code("oversize_text_100kb", json={**sms_body(1), "text": "x" * 100_000}, headers=good)
            await code("body_5mb", content=b"{" + b'"a":"' + b"x" * 5_000_000 + b'"}',
                       headers={**AUTH, "Idempotency-Key": "abuse-2", "Content-Type": "application/json"})
            await code("invalid_json", content=b"{not json", headers={**AUTH, "Idempotency-Key": "abuse-3",
                                                                       "Content-Type": "application/json"})
            await code("bad_phone", json={**sms_body(1), "recipient": "123"}, headers={**AUTH, "Idempotency-Key": "abuse-4"})
            await code("unknown_field", json={**sms_body(1), "evil": 1}, headers={**AUTH, "Idempotency-Key": "abuse-5"})
            await code("bad_idempotency", json=sms_body(1), headers={**AUTH, "Idempotency-Key": "bad key!"})
            await code("sql_injection_idem", json=sms_body(1), headers={**AUTH, "Idempotency-Key": "a';DROP TABLE jobs;--"})
            await code("huge_query", method="GET", path="/v1/activity/sms?limit=999999", headers=AUTH)
            await code("deep_offset", method="GET", path="/v1/activity/sms?offset=999999999", headers=AUTH)
            await code("path_traversal", method="GET", path="/v1/activity/sms/../../etc/passwd", headers=AUTH)
        abuse["server_alive_after"] = httpx.get(server.base + "/health", timeout=5).status_code == 200
        show("payload_abuse", abuse)

        # S6 connection exhaustion: hold many idle sockets
        phase("idle_connection_flood")
        socks = []
        opened = 0
        for _ in range(args.sockets):
            try:
                sock = socket.create_connection(("127.0.0.1", server.port), timeout=2)
                socks.append(sock)
                opened += 1
            except Exception:
                break
        await asyncio.sleep(3)
        health_during = None
        try:
            began = time.perf_counter()
            health_during = (httpx.get(server.base + "/health", timeout=10).status_code,
                             round((time.perf_counter() - began) * 1000, 1))
        except Exception as error:
            health_during = type(error).__name__
        for sock in socks:
            sock.close()
        await asyncio.sleep(2)
        show("idle_connection_flood", {"opened": opened, "health_during": health_during,
                                       "health_after": httpx.get(server.base + "/health", timeout=5).status_code})

        # S7 slow partial requests (slowloris style)
        phase("slowloris")
        slow = []
        for _ in range(args.slowloris):
            try:
                sock = socket.create_connection(("127.0.0.1", server.port), timeout=2)
                sock.send(b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nContent-Length: 1000\r\n")
                slow.append(sock)
            except Exception:
                break
        await asyncio.sleep(3)
        began = time.perf_counter()
        status_during = httpx.get(server.base + "/v1/status", headers=AUTH, timeout=10).status_code
        latency = round((time.perf_counter() - began) * 1000, 1)
        for sock in slow:
            sock.close()
        show("slowloris", {"held": len(slow), "status_during": status_during, "latency_ms": latency})

        # S8 handset path: poll storm + exactly-once handoff
        phase("handset_setup")
        async with client(server.base, 20) as http:
            recipients = [f"+91987000{n:04d}" for n in range(30)]
            for recipient in recipients:
                await http.put("/v1/consent", json={"recipient": recipient, "channel": "sms", "evidence": "load"},
                               headers=AUTH)
            code_resp = await http.post("/v1/handset/pairing-code", headers=AUTH)
            pair = await http.post("/v1/handset/pair", json={"code": code_resp.json()["code"], "name": "Load Phone"})
            token = pair.json()["token"]
        phone = {"Authorization": f"Bearer {token}"}

        phase("handset_empty_poll_storm_c100")
        show("handset_empty_poll_storm_c100", await timed(
            100, args.seconds, lambda i, n: ("POST", "/v1/handset/pull", {"headers": phone}), server.base))

        phase("handset_queue")
        queued = []
        stats = Stats()
        total_handset = args.handset_jobs
        async with client(server.base, 100) as http:
            queue = asyncio.Queue()
            for i in range(total_handset):
                queue.put_nowait(i)

            async def producer():
                while True:
                    try:
                        i = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        return
                    response = await call(http, stats, "POST", "/v1/messages",
                                          json=sms_body(i, recipients[i % len(recipients)], "handset"),
                                          headers={**AUTH, "Idempotency-Key": f"hs-{i}"})
                    if response is not None and response.status_code == 202:
                        queued.append(response.json()["id"])
            await asyncio.gather(*(producer() for _ in range(100)))
        show("handset_queue", stats.finish())

        phase("handset_concurrent_pull")
        pulled = []
        pull_stats = Stats()
        async with client(server.base, 50) as http:
            async def puller():
                idle = 0
                while idle < 3:
                    response = await call(http, pull_stats, "POST", "/v1/handset/pull", headers=phone)
                    if response is None or response.status_code != 200:
                        idle += 1
                        continue
                    job = response.json().get("job")
                    if not job:
                        idle += 1
                        await asyncio.sleep(0.05)
                        continue
                    idle = 0
                    pulled.append(job["id"])
                    for outcome in ("sent", "delivered"):
                        await call(http, pull_stats, "POST", f"/v1/handset/jobs/{job['id']}/result",
                                   json={"status": outcome}, headers=phone)
            await asyncio.gather(*(puller() for _ in range(50)))
        dupes = len(pulled) - len(set(pulled))
        show("handset_concurrent_pull", {**pull_stats.finish(), "queued": len(queued), "pulled": len(pulled),
                                         "unique_pulled": len(set(pulled)), "duplicate_handoffs": dupes,
                                         "missing": len(set(queued) - set(pulled))})
        show("handset_final", {"statuses": db_statuses(server, "handset")})

        # S9 spike & recovery
        phase("spike_c1000")
        spike = await timed(1000, min(args.seconds, 10), read("/v1/status"), server.base)
        show("spike_c1000", spike)
        phase("spike_recovery")
        await asyncio.sleep(5)
        began = time.perf_counter()
        r = httpx.get(server.base + "/v1/status", headers=AUTH, timeout=10)
        show("spike_recovery", {"status": r.status_code, "latency_ms": round((time.perf_counter() - began) * 1000, 1)})

        # S10 mixed soak
        phase("mixed_soak")
        stats = Stats()
        deadline = time.perf_counter() + args.soak
        mix_ids = []
        async with client(server.base, 80) as http:
            async def mixed(index):
                n = 0
                while time.perf_counter() < deadline:
                    n += 1
                    roll = (n + index) % 10
                    if roll < 5:
                        await call(http, stats, "GET", "/v1/status", headers=AUTH)
                    elif roll < 7:
                        await call(http, stats, "GET", "/v1/activity/sms?limit=50", headers=AUTH)
                    elif roll < 8:
                        await call(http, stats, "GET", "/v1/metrics", headers=AUTH)
                    else:
                        response = await call(http, stats, "POST", "/v1/messages", json=sms_body(n),
                                              headers={**AUTH, "Idempotency-Key": f"soak-{index}-{n}"})
                        if response is not None and response.status_code == 202:
                            mix_ids.append(response.json()["id"])
            await asyncio.gather(*(mixed(i) for i in range(80)))
        show("mixed_soak", stats.finish())
        phase("soak_drain")
        show("soak_drain", await drain_db(server, "simulator", args.drain_timeout))

        # S11 large-table reads
        phase("large_table_reads")
        pages = {}
        async with client(server.base, 4) as http:
            for label, path in (("first_page", "/v1/activity/sms?limit=100"),
                                ("offset_5000", "/v1/activity/sms?limit=100&offset=5000"),
                                ("offset_10000", "/v1/activity/sms?limit=100&offset=10000"),
                                ("metrics_24h", "/v1/metrics")):
                began = time.perf_counter()
                r = await http.get(path, headers=AUTH)
                pages[label] = {"status": r.status_code, "ms": round((time.perf_counter() - began) * 1000, 1)}
        show("large_table_reads", pages)

        phase("post_test_idle")
        await asyncio.sleep(8)
        report["server_alive"] = server.alive()
        report["health_after"] = httpx.get(server.base + "/health", timeout=5).status_code
        report["server_log_errors"] = sum(
            1 for line in Path(server.dir, "server.log").read_text().splitlines()
            if "Traceback" in line or "ERROR" in line)
    finally:
        sampler.stop_flag.set()
        sampler.join(3)
        report["resources"] = sampler.summary()
        report["resource_timeline"] = sampler.rows
        server.stop()

    # Rate-limit correctness (separate process, default-style small limit)
    print("\n== rate_limit_correctness", flush=True)
    limited = Server(limit=50)
    try:
        stats = Stats()
        async with client(limited.base, 200) as http:
            responses = await asyncio.gather(*(
                call(http, stats, "POST", "/v1/messages", json=sms_body(i),
                     headers={**AUTH, "Idempotency-Key": f"rl-{i}"}) for i in range(400)))
        accepted = sum(1 for r in responses if r is not None and r.status_code == 202)
        report["scenarios"]["rate_limit_correctness"] = {
            **stats.finish(), "limit_per_minute": 50, "accepted": accepted, "over_admit": max(0, accepted - 50)}
        print(json.dumps(report["scenarios"]["rate_limit_correctness"]), flush=True)
    finally:
        limited.stop()
        limited.cleanup()

    final_db = server.db
    report["db_final_mb"] = round(sum(p.stat().st_size for p in final_db.parent.glob(final_db.name + "*")
                                      if p.is_file()) / 1048576, 2)
    server.cleanup()
    Path(args.report).write_text(json.dumps(report, indent=2))
    print(f"\nreport -> {args.report}")
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=10)
    parser.add_argument("--soak", type=int, default=90)
    parser.add_argument("--sockets", type=int, default=2000)
    parser.add_argument("--slowloris", type=int, default=300)
    parser.add_argument("--handset-jobs", type=int, default=1000)
    parser.add_argument("--drain-timeout", type=int, default=240)
    parser.add_argument("--report", default="/tmp/httpphone-loadtest.json")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
