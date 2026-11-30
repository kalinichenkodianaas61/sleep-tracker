"""One-time migration of data.db from lab 11 format to lab 12 format.

Before: records(..., factor_id), audit_log(id, ts, action, item_id, details)
After:  users + records(..., user_id) + audit_log(..., user_id)
All existing records are given to one new user, the owner of the data.
Run once: py migrate_lab12.py
"""
import datetime
import getpass
import os
import pathlib
import shutil
import sqlite3

from werkzeug.security import generate_password_hash


def ask_credentials():
    login = input("Login for the owner of the existing records: ").strip()
    password = getpass.getpass("Password (at least 8 characters): ")
    if getpass.getpass("Repeat the password: ") != password:
        raise SystemExit("passwords do not match, nothing changed")
    return login, password


def main(login=None, password=None):
    db = os.environ.get("DB_PATH", "data.db")
    if not os.path.exists(db):
        print("no database found, nothing to migrate")
        return

    conn = sqlite3.connect(db)
    conn.isolation_level = None  # we control the transaction ourselves
    columns = [row[1] for row in conn.execute("PRAGMA table_info(records)")]
    if not columns:
        print("no records table, nothing to migrate")
        return
    if "factor_id" not in columns:
        raise SystemExit("database is older than lab 11: run 'py migrate.py' first")
    if "user_id" in columns:
        print("already migrated, nothing to do")
        return

    if login is None or password is None:
        login, password = ask_credentials()
    login = login.strip()
    if not 3 <= len(login) <= 50 or not 8 <= len(password) <= 128:
        raise SystemExit("login must be 3-50 characters, password 8-128, nothing changed")

    # backup first
    pathlib.Path("backups").mkdir(exist_ok=True)
    backup_path = f"backups/before-lab12-{datetime.date.today()}.db"
    shutil.copyfile(db, backup_path)
    print("backup saved:", backup_path)

    before = conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
    conn.execute("BEGIN")
    try:
        conn.execute("""CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            login TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            is_admin INTEGER NOT NULL DEFAULT 0,
            created TEXT NOT NULL)""")
        cur = conn.execute(
            "INSERT INTO users (login, password_hash, is_admin, created) VALUES (?, ?, 0, ?)",
            (login, generate_password_hash(password),
             datetime.datetime.now().isoformat(timespec="seconds")))
        owner_id = cur.lastrowid

        conn.execute("ALTER TABLE records RENAME TO records_old")
        conn.execute("""CREATE TABLE records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL, sleep TEXT NOT NULL,
            wake TEXT NOT NULL, quality INTEGER NOT NULL,
            factor_id INTEGER NOT NULL REFERENCES factors(id),
            user_id INTEGER NOT NULL REFERENCES users(id))""")
        conn.execute(
            """INSERT INTO records (id, date, sleep, wake, quality, factor_id, user_id)
               SELECT id, date, sleep, wake, quality, factor_id, ? FROM records_old""",
            (owner_id,))

        log_columns = [row[1] for row in conn.execute("PRAGMA table_info(audit_log)")]
        if not log_columns:
            conn.execute("""CREATE TABLE audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                action TEXT NOT NULL,
                item_id INTEGER,
                user_id INTEGER REFERENCES users(id),
                details TEXT)""")
        elif "user_id" not in log_columns:
            # old log lines keep an empty user_id: nobody knows who did them
            conn.execute("ALTER TABLE audit_log ADD COLUMN user_id INTEGER REFERENCES users(id)")

        after = conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
        if after != before:
            raise RuntimeError(f"records lost: was {before}, now {after}")
        conn.execute("DROP TABLE records_old")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")  # nothing is changed if something went wrong
        raise
    print(f"migrated {after} records to user '{login}', none lost")
    print("To make this user an administrator, run (once):")
    print(f"""  py -c "import sqlite3; c = sqlite3.connect('data.db'); """
          f"""c.execute('UPDATE users SET is_admin = 1 WHERE login = ?', ('{login}',)); c.commit()" """)


if __name__ == "__main__":
    main()
