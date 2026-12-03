"""Consistent online backup of the gateway database. Same as `python -m httpphone.backup`.

    python scripts/backup.py --db data/httpphone.sqlite3 --out /var/backups/httpphone --keep 14
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from httpphone.backup import BackupError, backup, main  # noqa: E402,F401

if __name__ == "__main__":
    sys.exit(main())
