import sqlite3

import pytest

PASSWORD = "correct-horse-1"
GOOD = {"date": "01-10-26", "sleep": "23:00", "wake": "07:00", "quality": 80}
TUNNEL = {"CF-Connecting-IP": "203.0.113.5"}


@pytest.fixture
def app_module(tmp_path, monkeypatch):
    # empty database for every test
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("SECRET_KEY", "test-secret-key")
    import app
    app.storage.init()
    app.app.config["TESTING"] = True
    return app


@pytest.fixture
def client(app_module):
    """A browser without any cookies."""
    return app_module.app.test_client()


@pytest.fixture
def make_client(app_module):
    """Factory: every call gives a new browser with its own cookies."""
    return app_module.app.test_client


def register(client, login="diana", password=PASSWORD):
    return client.post("/register", json={"login": login, "password": password})


@pytest.fixture
def user(client):
    """The same client, already registered and logged in as 'diana'."""
    assert register(client).status_code == 201
    return client


def make_admin(app_module, login):
    with app_module.storage.connect() as conn:
        conn.execute("UPDATE users SET is_admin = 1 WHERE login = ?", (login,))


@pytest.fixture
def admin(app_module, make_client):
    """A browser logged in as administrator."""
    c = make_client()
    assert register(c, "boss").status_code == 201
    make_admin(app_module, "boss")
    return c


# ---------- registration and login ----------

def test_register_logs_the_user_in(client):
    r = register(client)
    assert r.status_code == 201
    me = client.get("/me")
    assert me.status_code == 200
    assert me.get_json()["login"] == "diana"
    assert me.get_json()["is_admin"] is False


def test_register_rejects_short_login_and_password(client):
    assert client.post("/register", json={"login": "di", "password": PASSWORD}).status_code == 400
    assert client.post("/register", json={"login": "diana", "password": "short"}).status_code == 400
    assert client.post("/register", json={}).status_code == 400


def test_register_rejects_values_that_are_not_text(client):
    assert client.post("/register", json={"login": 12345, "password": PASSWORD}).status_code == 400
    assert client.post("/register", json={"login": "diana", "password": ["x"]}).status_code == 400


def test_register_taken_login_gives_409_ignoring_case(client, make_client):
    assert register(client, "diana").status_code == 201
    assert register(make_client(), "diana").status_code == 409
    assert register(make_client(), "DIANA").status_code == 409


def test_password_is_stored_only_as_hash(app_module, user):
    with app_module.storage.connect() as conn:
        stored = conn.execute("SELECT password_hash FROM users").fetchone()[0]
    assert PASSWORD not in stored
    assert stored.startswith(("scrypt:", "pbkdf2:"))


def test_user_cannot_make_themself_admin_through_register(client):
    r = client.post("/register", json={"login": "sneaky", "password": PASSWORD, "is_admin": True})
    assert r.status_code == 201
    assert client.get("/me").get_json()["is_admin"] is False
    assert client.get("/admin/export").status_code == 403


def test_login_with_right_password(user, make_client):
    other_browser = make_client()
    r = other_browser.post("/login", json={"login": "diana", "password": PASSWORD})
    assert r.status_code == 200
    assert other_browser.get("/me").status_code == 200


def test_login_with_wrong_password_gives_401(user, make_client):
    r = make_client().post("/login", json={"login": "diana", "password": "wrong-password"})
    assert r.status_code == 401


def test_login_error_does_not_show_which_logins_exist(user, make_client):
    wrong_password = make_client().post("/login", json={"login": "diana", "password": "wrong-password"})
    unknown_login = make_client().post("/login", json={"login": "nobody", "password": "wrong-password"})
    assert wrong_password.status_code == unknown_login.status_code == 401
    assert wrong_password.get_json() == unknown_login.get_json()


def test_login_rejects_values_that_are_not_text(client):
    assert client.post("/login", json={"login": 1, "password": 2}).status_code == 401
    assert client.post("/login", data="not json").status_code == 401


def test_logout_ends_the_session(user):
    assert user.get("/records").status_code == 200
    assert user.post("/logout").status_code == 200
    assert user.get("/records").status_code == 401


def test_session_cookie_has_security_flags(client):
    cookie = register(client).headers["Set-Cookie"]
    assert "HttpOnly" in cookie
    assert "Secure" in cookie
    assert "SameSite=Lax" in cookie


def test_forged_cookie_is_rejected(client):
    client.set_cookie("session", "forged-value")
    assert client.get("/records").status_code == 401


def test_session_of_deleted_user_is_rejected(app_module, user):
    with app_module.storage.connect() as conn:
        conn.execute("DELETE FROM users")
    assert user.get("/records").status_code == 401


# ---------- no session: 401 everywhere ----------

@pytest.mark.parametrize("method, path", [
    ("get", "/me"),
    ("get", "/records"),
    ("post", "/records"),
    ("delete", "/records/1"),
    ("get", "/report"),
    ("get", "/report/factors"),
])
def test_no_session_gives_401(client, method, path):
    assert getattr(client, method)(path).status_code == 401


# ---------- records belong to users ----------

def test_add_and_list_own_records(user):
    r = user.post("/records", json=GOOD)
    assert r.status_code == 201
    assert "id" in r.get_json()
    r = user.get("/records")
    assert r.status_code == 200
    data = r.get_json()
    assert len(data) == 1
    assert data[0]["factor"] == "без фактора"


def test_add_with_factor(user):
    user.post("/records", json={**GOOD, "factor": "кава"})
    assert user.get("/records").get_json()[0]["factor"] == "кава"


def test_users_do_not_see_each_others_records(user, make_client):
    user.post("/records", json=GOOD)
    second = make_client()
    register(second, "olena")
    assert second.get("/records").get_json() == []
    second.post("/records", json={**GOOD, "quality": 10})
    assert [r["quality"] for r in second.get("/records").get_json()] == [10]
    assert [r["quality"] for r in user.get("/records").get_json()] == [80]


def test_delete_own_record(user):
    new_id = user.post("/records", json=GOOD).get_json()["id"]
    assert user.delete(f"/records/{new_id}").status_code == 200
    assert user.get("/records").get_json() == []


def test_delete_foreign_record_gives_404_and_keeps_it(user, make_client):
    foreign_id = user.post("/records", json=GOOD).get_json()["id"]
    second = make_client()
    register(second, "olena")
    assert second.delete(f"/records/{foreign_id}").status_code == 404
    assert len(user.get("/records").get_json()) == 1


def test_delete_missing_record_gives_404(user):
    assert user.delete("/records/999").status_code == 404


def test_reports_count_only_own_records(user, make_client):
    user.post("/records", json={**GOOD, "quality": 40, "factor": "кава"})
    user.post("/records", json={**GOOD, "quality": 60, "factor": "кава"})
    user.post("/records", json={**GOOD, "quality": 90, "factor": "спорт"})
    second = make_client()
    register(second, "olena")
    second.post("/records", json={**GOOD, "quality": 5, "factor": "кава"})
    first = user.get("/report/factors").get_json()
    assert first[0] == {"factor": "спорт", "nights": 1, "avg_quality": 90.0}
    assert first[1] == {"factor": "кава", "nights": 2, "avg_quality": 50.0}
    assert second.get("/report/factors").get_json() == [
        {"factor": "кава", "nights": 1, "avg_quality": 5.0}]
    assert user.get("/report").get_json()["average_sleep"] == 8.0


def test_add_rejects_bad_date_format(user):
    assert user.post("/records", json={**GOOD, "date": "2026-10-01"}).status_code == 400


def test_add_rejects_text_quality(user):
    assert user.post("/records", json={**GOOD, "quality": "abc"}).status_code == 400


def test_add_rejects_quality_out_of_range(user):
    assert user.post("/records", json={**GOOD, "quality": 0}).status_code == 400
    assert user.post("/records", json={**GOOD, "quality": 101}).status_code == 400


def test_add_rejects_missing_field(user):
    bad = dict(GOOD)
    del bad["wake"]
    assert user.post("/records", json=bad).status_code == 400


def test_add_rejects_empty_factor(user):
    assert user.post("/records", json={**GOOD, "factor": "  "}).status_code == 400


def test_add_rejects_sql_injection_text(user):
    r = user.post("/records", json={**GOOD, "date": "'; DROP TABLE records; --"})
    assert r.status_code == 400
    assert user.get("/records").status_code == 200  # table is still there


def test_filter_by_quality(user):
    user.post("/records", json={**GOOD, "quality": 30})
    user.post("/records", json={**GOOD, "quality": 90})
    r = user.get("/records?min_quality=50&max_quality=100")
    assert [x["quality"] for x in r.get_json()] == [90]
    assert user.get("/records?min_quality=a&max_quality=b").status_code == 400


# ---------- administrator ----------

def test_admin_routes_without_session_give_401(client):
    assert client.get("/admin/export").status_code == 401
    assert client.get("/admin/log").status_code == 401
    assert client.delete("/admin/records/1").status_code == 401


def test_admin_routes_forbidden_for_regular_user(user):
    assert user.get("/admin/export").status_code == 403
    assert user.get("/admin/log").status_code == 403
    assert user.delete("/admin/records/1").status_code == 403


def test_old_admin_token_does_not_open_anything(client):
    headers = {"X-Admin-Token": "anything"}
    assert client.get("/admin/export", headers=headers).status_code == 401
    assert client.delete("/admin/records/1", headers=headers).status_code == 401


def test_admin_exports_records_of_everybody(user, admin):
    user.post("/records", json=GOOD)
    admin.post("/records", json={**GOOD, "quality": 11})
    exported = admin.get("/admin/export").get_json()
    assert sorted(r["quality"] for r in exported) == [11, 80]
    assert len({r["user_id"] for r in exported}) == 2


def test_admin_deletes_any_record_and_the_log_knows_who(user, admin):
    new_id = user.post("/records", json=GOOD).get_json()["id"]
    assert admin.delete(f"/admin/records/{new_id}").status_code == 200
    assert user.get("/records").get_json() == []
    assert admin.delete(f"/admin/records/{new_id}").status_code == 404
    log = admin.get("/admin/log").get_json()
    assert [row["action"] for row in log] == ["delete", "add"]  # newest first
    user_id, admin_id = user.get("/me").get_json()["id"], admin.get("/me").get_json()["id"]
    assert log[0]["user_id"] == admin_id  # the administrator deleted it
    assert log[1]["user_id"] == user_id   # the user added it


def test_admin_routes_are_closed_through_the_tunnel(user, admin):
    new_id = user.post("/records", json=GOOD).get_json()["id"]
    assert admin.get("/admin/export", headers=TUNNEL).status_code == 404
    assert admin.get("/admin/log", headers=TUNNEL).status_code == 404
    assert admin.delete(f"/admin/records/{new_id}", headers=TUNNEL).status_code == 404
    assert len(user.get("/records").get_json()) == 1


def test_admin_log_limit_must_be_a_number(admin):
    assert admin.get("/admin/log?limit=abc").status_code == 400
    assert admin.get("/admin/log?limit=5").status_code == 200


def test_own_delete_is_written_to_audit_log_with_user_id(user, admin):
    new_id = user.post("/records", json=GOOD).get_json()["id"]
    user.delete(f"/records/{new_id}")
    my_id = user.get("/me").get_json()["id"]
    log = admin.get("/admin/log").get_json()
    assert [(row["action"], row["user_id"]) for row in log] == [("delete", my_id), ("add", my_id)]


# ---------- /health ----------

def test_health_is_ok_without_login(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_health_is_open_for_tunnel_traffic(client):
    # the external monitor reaches the server through the tunnel
    assert client.get("/health", headers=TUNNEL).status_code == 200


def test_health_returns_503_when_database_fails(app_module, client, monkeypatch):
    def broken():
        raise sqlite3.OperationalError("unable to open database file")
    monkeypatch.setattr(app_module.storage, "connect", broken)
    response = client.get("/health")
    assert response.status_code == 503
    assert response.get_json() == {"status": "db_error"}
