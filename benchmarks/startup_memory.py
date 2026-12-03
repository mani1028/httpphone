"""Measure HTTPPhone startup on an isolated SQLite database without live providers.

Run from the checkout: PYTHONPATH=backend .venv/bin/python benchmarks/startup_memory.py
Run the same file against an older source path for comparison. Run in separate processes.
"""

import asyncio
import json
import os
import resource
import subprocess
import sys
import tempfile
import time

START = time.perf_counter()
from cryptography.fernet import Fernet

from httpphone.config import Settings
from httpphone.main import create_app


async def profile():
    with tempfile.TemporaryDirectory() as folder:
        settings = Settings(
            db=os.path.join(folder, "ram.sqlite3"), bootstrap={}, live_workspace="",
            cloud_workspaces=frozenset(), sms_url="", sms_user="", sms_pass="", public_url="",
            webhook_url="", webhook_secret="", max_per_minute=30,
            data_key=Fernet.generate_key().decode(), require_https=True,
        )
        app = create_app(settings)
        async with app.router.lifespan_context(app):
            elapsed = time.perf_counter() - START
            divisor = 1024 * 1024 if sys.platform == "darwin" else 1024
            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / divisor
            rss = int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(os.getpid())])) / 1024
            print(json.dumps({"peak_mib": round(peak, 2), "ready_rss_mib": round(rss, 2),
                              "ready_ms": round(elapsed * 1000, 1)}))


if __name__ == "__main__":
    asyncio.run(profile())

