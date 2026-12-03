"""Operator commands, run on the server that holds the database. Whoever can run them already controls the data.

    python -m httpphone.admin setup-code              show (or create) the one-time code for the first account
    python -m httpphone.admin list                    accounts and their workspaces
    python -m httpphone.admin create --workspace main --username you
    python -m httpphone.admin reset-password --username you
    python -m httpphone.admin sign-out-all [--username you]

With Docker:  docker compose exec gateway python -m httpphone.admin reset-password --username you
The gateway may keep running; it reads accounts from the database on every request.
"""

import argparse
import getpass
import os
import sys

from . import accounts
from .config import Settings
from .store import Actor, Problem, Store

CLI = Actor("cli", "server")


def open_store() -> Store:
    store = Store(Settings.load())
    # Create only the account tables if this database predates them. The full initialize() also settles jobs that were
    # mid-submission, which must only happen when the gateway itself starts.
    with store.connection(True) as db:
        db.executescript(accounts.SCHEMA)
    return store


def read_password(prompt="New password") -> str:
    supplied = os.environ.get("HTTPPHONE_NEW_PASSWORD")
    if supplied:
        return supplied
    if not sys.stdin.isatty():
        raise SystemExit("Run this in a terminal, or set HTTPPHONE_NEW_PASSWORD for the one command.")
    first = getpass.getpass(f"{prompt}: ")
    if first != getpass.getpass("Repeat it: "):
        raise SystemExit("The two entries differ.")
    return first


def run(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m httpphone.admin", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", help="database file (default: HTTPPHONE_DB, or data/httpphone.sqlite3)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup-code")
    commands.add_parser("list")
    create = commands.add_parser("create")
    create.add_argument("--workspace", default=None)
    create.add_argument("--username", required=True)
    reset = commands.add_parser("reset-password")
    reset.add_argument("--username", required=True)
    out = commands.add_parser("sign-out-all")
    out.add_argument("--username", default=None)
    args = parser.parse_args(argv)
    if args.db:
        os.environ["HTTPPHONE_DB"] = args.db

    store = open_store()
    try:
        if args.command == "setup-code":
            if not accounts.setup_needed(store):
                print("An account already exists, so there is no setup code. To get back in: reset-password.")
                return 0
            path = accounts.ensure_setup_code(store)
            print(f"Setup code: {accounts.read_setup_code(store)}\n(kept in {path} until the first account exists)")
        elif args.command == "list":
            rows = accounts.accounts(store)
            for row in rows:
                print(f"{row['username']:<24} workspace={row['workspace']}")
            if not rows:
                print("No accounts yet. Open the website and create the first one, or run: create --username NAME")
        elif args.command == "create":
            workspace = args.workspace or accounts.default_workspace(store)
            created = accounts.create_account(store, workspace, args.username, read_password("Password"), CLI,
                                              one_per_workspace=False)
            accounts.ensure_setup_code(store)
            print(f"Created {created['username']} in workspace {created['workspace']}.")
        elif args.command == "reset-password":
            found = accounts.reset_password(store, args.username, read_password(), CLI)
            print(f"Password for {found['username']} changed. Every browser was signed out.")
        elif args.command == "sign-out-all":
            with store.connection(True) as db:
                if args.username:
                    account = accounts.find_account(db, args.username)
                    if not account:
                        raise Problem(404, "No account has that username")
                    count = db.execute("DELETE FROM sessions WHERE account_id=?", (account["id"],)).rowcount
                else:
                    count = db.execute("DELETE FROM sessions").rowcount
            print(f"Signed out {count} session(s).")
    except Problem as error:
        print(f"Error: {error.detail}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
