import os
import sqlite3
from datetime import datetime

from models import SleepRecord, DEFAULT_FACTOR


def connect():
    # path is read on every call, so tests can use a temporary database
    conn = sqlite3.connect(os.environ.get("DB_PATH", "data.db"))
    conn.row_factory = sqlite3.Row
    # without this SQLite does not check links between tables
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _now():
    return datetime.now().isoformat(timespec="seconds")


def init():
    # create tables if missing
    with connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            login TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            is_admin INTEGER NOT NULL DEFAULT 0,
            created TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS factors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL, sleep TEXT NOT NULL,
            wake TEXT NOT NULL, quality INTEGER NOT NULL,
            factor_id INTEGER NOT NULL REFERENCES factors(id),
            user_id INTEGER NOT NULL REFERENCES users(id))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            action TEXT NOT NULL,
            item_id INTEGER,
            user_id INTEGER REFERENCES users(id),
            details TEXT)""")
        conn.execute("INSERT OR IGNORE INTO factors (name) VALUES (?)", (DEFAULT_FACTOR,))
        # an old database must be migrated first, the code cannot read it
        columns = [row["name"] for row in conn.execute("PRAGMA table_info(records)")]
        if "factor_id" not in columns:
            raise RuntimeError("old database format: run 'py migrate.py' first")
        if "user_id" not in columns:
            raise RuntimeError("old database format: run 'py migrate_lab12.py' first")


# ---------- users ----------

def add_user(login, password_hash):
    """Create a user and return the id. Raises sqlite3.IntegrityError if the login is taken."""
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO users (login, password_hash, is_admin, created) VALUES (?, ?, 0, ?)",
            (login, password_hash, _now()))
        return cur.lastrowid


def get_user_by_login(login):
    """Return the user as a dict or None. The comparison ignores letter case."""
    with connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE login = ?", (login,)).fetchone()
    return dict(row) if row else None


def get_user(user_id):
    """Return the user as a dict or None."""
    with connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


# ---------- records ----------

def _get_or_create_factor(conn, name):
    """Return id of the factor, create it if it is new."""
    conn.execute("INSERT OR IGNORE INTO factors (name) VALUES (?)", (name,))
    return conn.execute("SELECT id FROM factors WHERE name = ?", (name,)).fetchone()["id"]


def _log(conn, action, item_id, user_id, details):
    """Write one line to the audit log. user_id is the person who did the action."""
    conn.execute(
        "INSERT INTO audit_log (ts, action, item_id, user_id, details) VALUES (?, ?, ?, ?, ?)",
        (_now(), action, item_id, user_id, details))


def load(user_id=None):
    """Records of one user as SleepRecord objects. Without user_id: records of everybody."""
    sql = """SELECT r.id, r.user_id, r.date, r.sleep, r.wake, r.quality, f.name AS factor
             FROM records r JOIN factors f ON f.id = r.factor_id"""
    params = ()
    if user_id is not None:
        sql += " WHERE r.user_id = ?"
        params = (user_id,)
    sql += " ORDER BY r.id"
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [SleepRecord.from_row(r) for r in rows]


def add(record, user_id):
    """Save a SleepRecord that belongs to user_id, return its new id."""
    # values only via ?
    with connect() as conn:
        factor_id = _get_or_create_factor(conn, record.factor)
        cur = conn.execute(
            "INSERT INTO records (date, sleep, wake, quality, factor_id, user_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (record.date, record.sleep, record.wake, record.quality, factor_id, user_id))
        new_id = cur.lastrowid
        _log(conn, "add", new_id, user_id,
             f"{record.date} {record.sleep}-{record.wake}, quality {record.quality}, "
             f"factor {record.factor}")
        return new_id


def delete(item_id, actor_id, owner_id=None):
    """Delete a record, return True if it existed.

    actor_id is who deletes (goes to the audit log). With owner_id only that
    user's record can be deleted, a foreign record looks like a missing one.
    """
    where = "id = ?"
    params = [item_id]
    if owner_id is not None:
        where += " AND user_id = ?"
        params.append(owner_id)
    with connect() as conn:
        row = conn.execute(f"SELECT date FROM records WHERE {where}", params).fetchone()
        if row is None:
            return False
        cur = conn.execute(f"DELETE FROM records WHERE {where}", params)
        if cur.rowcount == 0:
            return False
        _log(conn, "delete", item_id, actor_id, f"date {row['date']}")
        return True


def factor_report(user_id):
    """Report with JOIN: nights and average quality per factor for one user."""
    with connect() as conn:
        rows = conn.execute(
            """SELECT f.name AS factor, COUNT(*) AS nights,
                      ROUND(AVG(r.quality), 1) AS avg_quality
               FROM records r JOIN factors f ON f.id = r.factor_id
               WHERE r.user_id = ?
               GROUP BY f.id
               ORDER BY avg_quality DESC, f.name""", (user_id,)).fetchall()
    return [dict(r) for r in rows]


def load_log(limit=50):
    """Last lines of the audit log, newest first."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, ts, action, item_id, user_id, details "
            "FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]
