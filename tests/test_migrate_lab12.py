import sqlite3

import pytest

import migrate_lab12
import storage


def make_lab11_database(path):
    """Create a database in the lab 11 format with two records and one log line."""
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE factors (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                     "name TEXT NOT NULL UNIQUE)")
        conn.execute("INSERT INTO factors (name) VALUES ('без фактора'), ('кава')")
        conn.execute("""CREATE TABLE records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL, sleep TEXT NOT NULL,
            wake TEXT NOT NULL, quality INTEGER NOT NULL,
            factor_id INTEGER NOT NULL REFERENCES factors(id))""")
        conn.execute("INSERT INTO records (date, sleep, wake, quality, factor_id) VALUES "
                     "('01-10-26', '23:00', '07:00', 80, 1), ('02-10-26', '01:00', '06:00', 40, 2)")
        conn.execute("""CREATE TABLE audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, action TEXT NOT NULL,
            item_id INTEGER, details TEXT)""")
        conn.execute("INSERT INTO audit_log (ts, action, item_id, details) "
                     "VALUES ('2026-11-18T10:00:00', 'add', 1, 'old line')")


@pytest.fixture
def old_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "data.db"))
    monkeypatch.chdir(tmp_path)  # the backup goes to ./backups
    make_lab11_database(tmp_path / "data.db")
    return tmp_path


def test_all_records_go_to_the_new_user(old_db):
    migrate_lab12.main("diana", "long-password-1")
    storage.init()  # the new code accepts the migrated database
    users = storage.get_user_by_login("diana")
    records = storage.load(users["id"])
    assert [(r.date, r.quality, r.factor) for r in records] == [
        ("01-10-26", 80, "без фактора"), ("02-10-26", 40, "кава")]
    assert len(storage.load()) == 2


def test_password_is_hashed_and_user_is_not_admin(old_db):
    migrate_lab12.main("diana", "long-password-1")
    user = storage.get_user_by_login("diana")
    assert "long-password-1" not in user["password_hash"]
    assert user["is_admin"] == 0


def test_backup_is_made_before_the_change(old_db):
    migrate_lab12.main("diana", "long-password-1")
    backups = list((old_db / "backups").glob("before-lab12-*.db"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as conn:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(records)")]
    assert "user_id" not in columns


def test_old_log_lines_are_kept_with_empty_user(old_db):
    migrate_lab12.main("diana", "long-password-1")
    log = storage.load_log()
    assert len(log) == 1
    assert log[0]["details"] == "old line"
    assert log[0]["user_id"] is None


def test_second_run_changes_nothing(old_db, capsys):
    migrate_lab12.main("diana", "long-password-1")
    migrate_lab12.main("other", "long-password-2")
    assert "already migrated" in capsys.readouterr().out
    assert storage.get_user_by_login("other") is None


def test_weak_password_changes_nothing(old_db):
    with pytest.raises(SystemExit):
        migrate_lab12.main("diana", "short")
    with sqlite3.connect(old_db / "data.db") as conn:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(records)")]
    assert "user_id" not in columns


def test_database_older_than_lab11_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "data.db"))
    monkeypatch.chdir(tmp_path)
    with sqlite3.connect(tmp_path / "data.db") as conn:
        conn.execute("CREATE TABLE records (id INTEGER PRIMARY KEY, date TEXT, quality INTEGER)")
    with pytest.raises(SystemExit, match="migrate.py"):
        migrate_lab12.main("diana", "long-password-1")
