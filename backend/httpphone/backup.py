"""Consistent online backups of the gateway database, safe while the gateway is serving traffic.

    python -m httpphone.backup --db data/httpphone.sqlite3 --out /var/backups/httpphone --keep 14

Uses SQLite's backup API (not a file copy, which can capture a half-written WAL), verifies the copy, writes it
with owner-only permissions and removes the oldest backups beyond --keep. The gateway also calls `backup_if_due`
on its own schedule (HTTPPHONE_BACKUP_HOURS). If HTTPPHONE_DATA_KEY is set the backup holds encrypted values:
store that key separately, a backup without it cannot be read.
"""

import argparse
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

PREFIX = "httpphone-"
SUFFIX = ".sqlite3"


class BackupError(RuntimeError):
    pass


def existing(out: Path) -> list[Path]:
    return sorted(out.glob(f"{PREFIX}*{SUFFIX}"))


def backup(db: Path, out: Path, keep: int, now: float | None = None) -> Path:
    db, out = Path(db), Path(out)
    if not db.is_file():
        raise BackupError(f"Database not found: {db}")
    out.mkdir(parents=True, exist_ok=True)
    os.chmod(out, 0o700)
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime(now))
    target = out / f"{PREFIX}{stamp}{SUFFIX}"
    partial = target.with_name(f"{target.stem}.{os.getpid()}.{time.monotonic_ns()}.partial")
    old_mask = os.umask(0o077)
    try:
        with closing(sqlite3.connect(db, timeout=30)) as source, \
                closing(sqlite3.connect(partial)) as copy:
            source.backup(copy)
            copy.execute("PRAGMA journal_mode=DELETE")  # one self-contained file, no -wal/-shm beside it
            verdict = copy.execute("PRAGMA integrity_check").fetchone()[0]
            if verdict != "ok":
                raise BackupError(f"Backup failed its integrity check: {verdict}")
        os.replace(partial, target)
    finally:
        os.umask(old_mask)
        partial.unlink(missing_ok=True)
    for stale in existing(out)[:-keep] if keep > 0 else []:
        stale.unlink()
    return target


def backup_if_due(db: Path, out: Path, keep: int, every_hours: int, now: float | None = None) -> Path | None:
    """Take a backup unless the newest one is younger than `every_hours`. Returns the new file or None."""
    if every_hours <= 0:
        return None
    clock = time.time() if now is None else now
    newest = existing(Path(out))[-1:] if Path(out).is_dir() else []
    if newest and clock - newest[0].stat().st_mtime < every_hours * 3600:
        return None
    return backup(db, out, keep, clock)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=Path(os.environ.get("HTTPPHONE_DB", "data/httpphone.sqlite3")))
    parser.add_argument("--out", type=Path, required=True, help="directory that receives the backups")
    parser.add_argument("--keep", type=int, default=14, help="backups to keep (default 14)")
    args = parser.parse_args(argv)
    if args.keep < 1:
        parser.error("--keep must be at least 1")
    try:
        print(backup(args.db, args.out, args.keep))
    except BackupError as error:
        raise SystemExit(str(error)) from error
    return 0


if __name__ == "__main__":
    sys.exit(main())
