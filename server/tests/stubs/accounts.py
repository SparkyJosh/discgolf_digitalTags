"""Test stand-in for the league app's `accounts` module.

The tag code imports a few database helpers from the league website's
`accounts` module, which is not part of this repository. This file provides
just those helpers so the tests can run here. It is only put on the import path
by tests/run_tests.py, and only when the real module can't be found, so it never
replaces the real one. Don't deploy it.
"""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def connect(database):
    """Open an existing database (never creates one), rows readable by column name."""
    con = sqlite3.connect(Path(database).resolve().as_uri() + "?mode=rw", uri=True, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


@contextmanager
def transaction(database):
    """One write transaction: committed on success, rolled back on any error."""
    con = connect(database)
    try:
        con.execute("BEGIN IMMEDIATE")
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def initialize(database):
    """Create the one table the tag code writes to besides its own: the audit log."""
    with transaction(database) as con:
        con.execute("""CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY,
            ts TEXT NOT NULL,
            actor_id INTEGER,
            action TEXT NOT NULL,
            details TEXT NOT NULL)""")


def audit(con, actor_id, action, details):
    con.execute("INSERT INTO audit_log(ts, actor_id, action, details) VALUES (?, ?, ?, ?)",
                (utc_now(), actor_id, action, json.dumps(details, sort_keys=True)))
