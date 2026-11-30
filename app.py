import os
import sqlite3
from contextlib import closing
from datetime import datetime

from dotenv import load_dotenv
from flask import Flask, abort, jsonify, request, session
from flask_cors import CORS
from werkzeug.security import check_password_hash, generate_password_hash

import logic
import storage
from models import DEFAULT_FACTOR, SleepRecord

load_dotenv()

app = Flask(__name__)
# the app must not start without the signing key, that is good
app.config["SECRET_KEY"] = os.environ["SECRET_KEY"]
# the cookie is sent only over https, JavaScript cannot read it
# set COOKIE_SECURE=0 in .env only for local debugging over plain http
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("COOKIE_SECURE", "1") != "0"
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

# supports_credentials lets the browser send the session cookie from the frontend
CORS(app, origins=["https://kalinichenko2.pp.ua", "http://localhost:8080"],
     supports_credentials=True)
storage.init()

# used to spend the same time on unknown logins as on wrong passwords
DUMMY_HASH = generate_password_hash("not-a-real-password")


# ---------- JSON errors ----------

@app.errorhandler(401)
def unauthorized(_error):
    return jsonify({"error": "login required"}), 401


@app.errorhandler(403)
def forbidden(_error):
    return jsonify({"error": "forbidden"}), 403


@app.errorhandler(404)
def not_found(_error):
    return jsonify({"error": "not found"}), 404


# ---------- users and sessions ----------

def json_body():
    """JSON object from the request, an empty dict if the body is missing or not an object."""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def current_user():
    """Return the users row of the current session or stop the request with 401."""
    user_id = session.get("user_id")
    if user_id is None:
        abort(401)
    user = storage.get_user(user_id)
    if user is None:
        session.clear()
        abort(401)
    return user


def require_admin():
    # admin routes never work through the tunnel (rule from lab 10)
    if "CF-Connecting-IP" in request.headers:
        abort(404)
    user = current_user()
    if not user["is_admin"]:
        abort(403)
    return user


@app.post("/register")
def register_user():
    data = json_body()
    login, password = data.get("login", ""), data.get("password", "")
    if not isinstance(login, str) or not isinstance(password, str):
        return jsonify({"error": "login and password must be text"}), 400
    login = login.strip()
    if not 3 <= len(login) <= 50 or not 8 <= len(password) <= 128:
        return jsonify({"error": "login 3-50 characters, password 8-128 characters"}), 400
    try:
        user_id = storage.add_user(login, generate_password_hash(password))
    except sqlite3.IntegrityError:
        return jsonify({"error": "login is taken"}), 409
    session.clear()
    session["user_id"] = user_id
    return jsonify({"id": user_id}), 201


@app.post("/login")
def login_user():
    data = json_body()
    login, password = data.get("login", ""), data.get("password", "")
    if not isinstance(login, str) or not isinstance(password, str):
        login, password = "", ""
    user = storage.get_user_by_login(login.strip())
    # one hash check in every case, so the answer time does not show which logins exist
    password_ok = check_password_hash(user["password_hash"] if user else DUMMY_HASH, password)
    if user is None or not password_ok:
        # one message for both cases on purpose
        return jsonify({"error": "wrong login or password"}), 401
    session.clear()
    session["user_id"] = user["id"]
    return jsonify({"id": user["id"]})


@app.post("/logout")
def logout_user():
    session.clear()
    return jsonify({"ok": True})


@app.get("/me")
def me():
    user = current_user()
    return jsonify({"id": user["id"], "login": user["login"],
                    "is_admin": bool(user["is_admin"])})


# ---------- records of the current user ----------

@app.get("/records")
def list_records():
    user = current_user()
    records = storage.load(user["id"])
    # optional filter ?min_quality=3&max_quality=5
    lo = request.args.get("min_quality")
    hi = request.args.get("max_quality")
    if lo is not None and hi is not None:
        try:
            records = logic.find_by_quality(records, int(lo), int(hi))
        except ValueError:
            return jsonify({"error": "min_quality and max_quality must be an integer"}), 400
    return jsonify([r.to_dict() for r in records])


@app.post("/records")
def add_record():
    user = current_user()
    data = request.get_json(silent=True)
    if data is None:  # no JSON body
        return jsonify({"error": "expected JSON"}), 400
    for f in ("date", "sleep", "wake", "quality"):
        if f not in data:
            return jsonify({"error": f"no field {f}"}), 400
    try:
        # validate formats, otherwise report would crash later
        datetime.strptime(data["date"], "%d-%m-%y")
        datetime.strptime(data["sleep"], "%H:%M")
        datetime.strptime(data["wake"], "%H:%M")
        # the class checks quality and factor itself
        record = SleepRecord(data["date"], data["sleep"], data["wake"],
                             data["quality"], data.get("factor", DEFAULT_FACTOR))
    except (ValueError, TypeError):
        return jsonify({"error": "date DD-MM-YY, time HH:MM, quality 1-100, "
                                 "factor up to 50 characters"}), 400
    new_id = storage.add(record, user["id"])
    return jsonify({"id": new_id}), 201


@app.delete("/records/<int:item_id>")
def delete_own_record(item_id):
    user = current_user()
    # a foreign record gives 404, not 403, so its existence is not confirmed
    if storage.delete(item_id, actor_id=user["id"], owner_id=user["id"]):
        return jsonify({"deleted": item_id})
    return jsonify({"error": "not found"}), 404


@app.get("/report/factors")
def report_factors():
    user = current_user()
    # report built with JOIN of records and factors
    return jsonify(storage.factor_report(user["id"]))


@app.get("/report")
def report():
    user = current_user()
    return jsonify({"average_sleep": logic.average_sleep(storage.load(user["id"]))})


# ---------- health check for the external monitor ----------

@app.get("/health")
def health():
    # no login and no CF-Connecting-IP check: the monitor comes through the tunnel
    try:
        with closing(storage.connect()) as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception:
        return jsonify({"status": "db_error"}), 503
    return jsonify({"status": "ok"})


# ---------- admin routes: administrator session, not through the tunnel ----------

@app.delete("/admin/records/<int:item_id>")
def admin_delete_record(item_id):
    admin = require_admin()
    if storage.delete(item_id, actor_id=admin["id"]):
        return jsonify({"deleted": item_id})
    return jsonify({"error": "not found"}), 404


@app.get("/admin/export")
def export_records():
    require_admin()
    return jsonify([r.to_dict() for r in storage.load()])


@app.get("/admin/log")
def admin_log():
    require_admin()
    try:
        limit = int(request.args.get("limit", 50))
    except ValueError:
        return jsonify({"error": "limit must be an integer"}), 400
    limit = max(1, min(limit, 500))  # keep it reasonable
    return jsonify(storage.load_log(limit))


if __name__ == "__main__":
    app.run()
