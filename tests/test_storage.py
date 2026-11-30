import sqlite3

import pytest

import storage
from models import SleepRecord


@pytest.fixture
def db(tmp_path, monkeypatch):
    # empty database for every test
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    storage.init()


@pytest.fixture
def uid(db):
    """Id of one ready user."""
    return storage.add_user("diana", "hash-1")


def test_add_and_load_returns_objects(uid):
    new_id = storage.add(SleepRecord("01-10-26", "23:00", "07:00", 80, "кава"), uid)
    records = storage.load(uid)
    assert len(records) == 1
    assert isinstance(records[0], SleepRecord)
    assert records[0].id == new_id
    assert records[0].user_id == uid
    assert records[0].factor == "кава"


def test_load_returns_only_records_of_the_user(uid):
    other = storage.add_user("olena", "hash-2")
    storage.add(SleepRecord("01-10-26", "23:00", "07:00", 80), uid)
    storage.add(SleepRecord("02-10-26", "23:00", "07:00", 70), other)
    assert [r.quality for r in storage.load(uid)] == [80]
    assert [r.quality for r in storage.load(other)] == [70]
    assert len(storage.load()) == 2  # without user_id: everybody


def test_same_factor_is_stored_once(uid):
    storage.add(SleepRecord("01-10-26", "23:00", "07:00", 80, "кава"), uid)
    storage.add(SleepRecord("02-10-26", "23:00", "07:00", 70, "кава"), uid)
    with storage.connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM factors WHERE name = 'кава'").fetchone()[0]
    assert count == 1


def test_foreign_key_to_factor_is_enforced(uid):
    # record with a factor that does not exist must be rejected
    with pytest.raises(sqlite3.IntegrityError):
        with storage.connect() as conn:
            conn.execute("INSERT INTO records (date, sleep, wake, quality, factor_id, user_id) "
                         "VALUES ('01-10-26', '23:00', '07:00', 80, 999, ?)", (uid,))


def test_foreign_key_to_user_is_enforced(db):
    # record of a user that does not exist must be rejected
    with pytest.raises(sqlite3.IntegrityError):
        storage.add(SleepRecord("01-10-26", "23:00", "07:00", 80), 999)


def test_login_is_unique_ignoring_case(uid):
    with pytest.raises(sqlite3.IntegrityError):
        storage.add_user("DIANA", "hash-3")
    assert storage.get_user_by_login("Diana")["id"] == uid


def test_get_user_returns_none_for_unknown(db):
    assert storage.get_user(999) is None
    assert storage.get_user_by_login("nobody") is None


def test_delete_with_owner_only_deletes_own_record(uid):
    other = storage.add_user("olena", "hash-2")
    new_id = storage.add(SleepRecord("01-10-26", "23:00", "07:00", 80), uid)
    assert storage.delete(new_id, actor_id=other, owner_id=other) is False
    assert len(storage.load(uid)) == 1
    assert storage.delete(new_id, actor_id=uid, owner_id=uid) is True


def test_delete_without_owner_is_for_administrators(uid):
    admin_id = storage.add_user("boss", "hash-2")
    new_id = storage.add(SleepRecord("01-10-26", "23:00", "07:00", 80), uid)
    assert storage.delete(new_id, actor_id=admin_id) is True
    assert storage.load(uid) == []


def test_audit_log_gets_add_and_delete_with_user_id(uid):
    new_id = storage.add(SleepRecord("01-10-26", "23:00", "07:00", 80), uid)
    assert storage.delete(new_id, actor_id=uid, owner_id=uid) is True
    log = storage.load_log()
    assert [row["action"] for row in log] == ["delete", "add"]  # newest first
    assert [row["user_id"] for row in log] == [uid, uid]
    assert log[0]["item_id"] == new_id
    assert log[0]["ts"]


def test_delete_missing_is_not_logged(uid):
    assert storage.delete(999, actor_id=uid, owner_id=uid) is False
    assert storage.load_log() == []


def test_factor_report_uses_join(uid):
    storage.add(SleepRecord("01-10-26", "23:00", "07:00", 40, "кава"), uid)
    storage.add(SleepRecord("02-10-26", "23:00", "07:00", 60, "кава"), uid)
    storage.add(SleepRecord("03-10-26", "23:00", "07:00", 90, "спорт"), uid)
    assert storage.factor_report(uid) == [
        {"factor": "спорт", "nights": 1, "avg_quality": 90.0},
        {"factor": "кава", "nights": 2, "avg_quality": 50.0},
    ]


def test_init_refuses_old_database_without_user_id(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "old.db"))
    with sqlite3.connect(tmp_path / "old.db") as conn:  # lab 11 format
        conn.execute("CREATE TABLE factors (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                     "name TEXT NOT NULL UNIQUE)")
        conn.execute("CREATE TABLE records (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                     "date TEXT, sleep TEXT, wake TEXT, quality INTEGER, factor_id INTEGER)")
    with pytest.raises(RuntimeError, match="migrate_lab12"):
        storage.init()
