"""Demo of the lab 12 requirements against a running demo server.

Start the demo server first, in its own window, with a throwaway database:
    $env:SECRET_KEY = "demo-secret"
    $env:DB_PATH = "demo.db"
    py -m waitress --listen=127.0.0.1:8001 app:app
Then, in another window, from the same folder: py demo_check.py
The real data.db is never touched. Delete demo.db when you are done.
"""
import http.cookiejar
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8001"
DB = "demo.db"
PASSWORD = "demo-password-1"
RECORD = {"date": "30-11-26", "sleep": "23:00", "wake": "07:00", "quality": 80}

failed = 0


def browser():
    """A new 'browser': it has its own cookies, so it is a separate person."""
    # Python refuses to send Secure cookies over plain http, allow it for this local demo
    policy = http.cookiejar.DefaultCookiePolicy(secure_protocols=("https", "wss", "http"))
    jar = http.cookiejar.CookieJar(policy)
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def call(who, method, path, body=None, headers=None):
    """Send a request, return (status, answer). Errors like 401 are normal answers here."""
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with who.open(request) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, raw.decode()


def check(title, got, expected, extra=""):
    global failed
    ok = got == expected
    if not ok:
        failed += 1
    print(f"{'OK  ' if ok else 'FAIL'}  {title}: {got}" + (f"   {extra}" if extra else ""))


def main():
    if not os.path.exists(DB):
        sys.exit("demo.db not found: start the demo server first (see the top of this file)")
    with sqlite3.connect(DB) as conn:
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0:
            sys.exit("demo.db already has users from an earlier run: stop the demo server, "
                     "delete demo.db and start the server again")

    ann, bob, boss, anonymous = browser(), browser(), browser(), browser()

    print("\n=== Реєстрація і вхід ===")
    status, _ = call(ann, "POST", "/register", {"login": "demo_ann", "password": PASSWORD})
    check("реєстрація demo_ann", status, 201)
    status, _ = call(browser(), "POST", "/register", {"login": "DEMO_ANN", "password": PASSWORD})
    check("той самий логін іншими літерами", status, 409)
    status, _ = call(browser(), "POST", "/register", {"login": "x", "password": "short"})
    check("надто короткі логін і пароль", status, 400)
    status, wrong_password = call(browser(), "POST", "/login",
                                  {"login": "demo_ann", "password": "wrong-password"})
    check("вхід з неправильним паролем", status, 401, wrong_password["error"])
    status, unknown_login = call(browser(), "POST", "/login",
                                 {"login": "nobody", "password": "wrong-password"})
    check("вхід з неіснуючим логіном", status, 401, unknown_login["error"])
    check("повідомлення однакові, логіни не розкриваються", wrong_password == unknown_login, True)

    print("\n=== Без входу ===")
    for path in ("/records", "/report", "/me"):
        status, _ = call(anonymous, "GET", path)
        check(f"GET {path} без входу", status, 401)
    status, _ = call(anonymous, "POST", "/records", RECORD)
    check("POST /records без входу", status, 401)

    print("\n=== Кожен бачить лише свої записи ===")
    status, created = call(ann, "POST", "/records", RECORD)
    check("demo_ann додала запис", status, 201)
    record_id = created["id"]
    call(bob, "POST", "/register", {"login": "demo_bob", "password": PASSWORD})
    status, bobs_list = call(bob, "GET", "/records")
    check("demo_bob бачить записів", len(bobs_list), 0)
    status, anns_list = call(ann, "GET", "/records")
    check("demo_ann бачить записів", len(anns_list), 1)
    status, _ = call(bob, "DELETE", f"/records/{record_id}")
    check("demo_bob видаляє запис demo_ann", status, 404)
    status, anns_list = call(ann, "GET", "/records")
    check("запис demo_ann на місці", len(anns_list), 1)

    print("\n=== Адмінка ===")
    status, _ = call(anonymous, "GET", "/admin/log")
    check("/admin/log без входу", status, 401)
    status, _ = call(ann, "GET", "/admin/log")
    check("/admin/log зі звичайного акаунта", status, 403)
    call(boss, "POST", "/register", {"login": "demo_boss", "password": PASSWORD})
    with sqlite3.connect(DB) as conn:  # the role is given by hand in the database, there is no route for it
        conn.execute("UPDATE users SET is_admin = 1 WHERE login = 'demo_boss'")
    print("      (роль адміністратора для demo_boss призначена вручну в базі)")
    status, log = call(boss, "GET", "/admin/log")
    check("/admin/log з акаунта адміністратора", status, 200)
    status, _ = call(boss, "GET", "/admin/log", headers={"CF-Connecting-IP": "203.0.113.5"})
    check("/admin/log адміністратора через тунель (заголовок Cloudflare)", status, 404)
    status, _ = call(boss, "DELETE", f"/admin/records/{record_id}")
    check("адміністратор видаляє запис demo_ann", status, 200)

    print("\n=== Журнал дій (кожен рядок має user_id) ===")
    status, log = call(boss, "GET", "/admin/log")
    for row in reversed(log):
        print(f"      {row['ts']}  {row['action']:<7} запис {row['item_id']}  user_id={row['user_id']}")
    check("у журналі додавання і видалення", [row["action"] for row in log], ["delete", "add"])
    check("кожен рядок має user_id", all(row["user_id"] is not None for row in log), True)

    print("\n=== Вихід ===")
    status, _ = call(ann, "POST", "/logout")
    check("demo_ann виходить", status, 200)
    status, _ = call(ann, "GET", "/records")
    check("після виходу GET /records", status, 401)

    print("\nВСІ ПЕРЕВІРКИ ПРОЙДЕНО" if failed == 0 else f"\nПРОВАЛЕНО ПЕРЕВІРОК: {failed}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
