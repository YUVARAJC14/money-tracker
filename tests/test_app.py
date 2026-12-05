import datetime as dt

import pytest
from fastapi.testclient import TestClient

import main


@pytest.fixture()
def client(db):
    with TestClient(main.app) as c:
        yield c


def login(client):
    r = client.post("/login", data={"password": "test-password"}, follow_redirects=False)
    assert r.status_code == 303


def test_pages_require_login(client):
    r = client.get("/day/2026-01-02", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_wrong_password_rejected(client):
    r = client.post("/login", data={"password": "nope"}, follow_redirects=False)
    assert "error" in r.headers["location"]


def test_full_flow(client):
    login(client)
    client.post("/balance", data={"day": "2026-01-01", "account_id": 1, "actual": "11459.61"})
    client.post("/add", data={
        "day": "2026-01-02", "amount": "300", "direction": "in",
        "account": "GPay/Bank", "person": "Sudharsan", "category": "friends", "note": "drinks",
    })
    client.post("/balance", data={"day": "2026-01-02", "account_id": 1, "actual": "11759.61"})

    page = client.get("/day/2026-01-02")
    assert page.status_code == 200
    assert "Sudharsan" in page.text
    assert "matches" in page.text

    for url in ["/people", "/month/2026-01", "/month", "/trash", "/export.csv", "/sw.js"]:
        assert client.get(url).status_code == 200, url
    assert "Sudharsan" in client.get("/export.csv").text


def test_delete_and_restore_flow(client):
    login(client)
    client.post("/add", data={"day": "2026-01-02", "amount": "50", "direction": "out",
                              "account": "GPay/Bank", "person": "", "category": "food", "note": "tea"})
    assert "tea" in client.get("/day/2026-01-02").text
    client.post("/delete/1", data={"back": "/day/2026-01-02"})
    assert "tea" not in client.get("/day/2026-01-02").text
    trash = client.get("/trash").text
    assert "tea" not in trash and "Hidden entry" in trash and "50.00" in trash
    client.post("/restore/1")
    assert "tea" in client.get("/day/2026-01-02").text


def test_bad_input_shows_message(client):
    login(client)
    r = client.post("/add", data={"day": "2026-01-02", "amount": "abc", "direction": "out",
                                  "account": "GPay/Bank"}, follow_redirects=True)
    assert "Amount must be a number" in r.text


def test_open_redirect_blocked(client):
    login(client)
    r = client.post("/delete/1", data={"back": "https://evil.example"}, follow_redirects=False)
    assert r.headers["location"].startswith("/")
    assert "evil" not in r.headers["location"]


def test_undo_toast_and_restore(client):
    login(client)
    client.post("/add", data={"day": "2026-01-02", "amount": "50", "direction": "out",
                              "account": "GPay/Bank", "person": "Muthu", "category": "food", "note": "tea"})
    r = client.post("/delete/1", data={"back": "/day/2026-01-02"}, follow_redirects=False)
    assert r.headers["location"] == "/day/2026-01-02?undo=1"
    page = client.get("/day/2026-01-02?undo=1")
    assert "Undo" in page.text and "Moved to trash" in page.text
    client.post("/restore/1", data={"back": "/day/2026-01-02"})
    assert "tea" in client.get("/day/2026-01-02").text


def test_week_strip_and_quick_people(client):
    login(client)
    for who in ["Bharath", "Bharath", "Muthu"]:
        client.post("/add", data={"day": "2026-01-02", "amount": "10", "direction": "out",
                                  "account": "GPay/Bank", "person": who, "category": "food"})
    page = client.get("/day/2026-01-02").text
    assert page.count('class="day-chip') == 61
    assert page.index('data-person="Bharath"') < page.index('data-person="Muthu"')
    assert "/static/css/app.css" in page and "/static/js/app.js" in page
    assert client.get("/static/css/app.css").status_code == 200
    assert client.get("/static/js/app.js").status_code == 200


def _add(client, **over):
    data = {"day": "2025-01-05", "amount": "20", "direction": "out", "account": "GPay/Bank",
            "person": "", "why": "", "category": ""}
    data.update(over)
    return client.post("/add", data=data, follow_redirects=False)


def test_spent_means_cash_and_sent_means_upi(client, db):
    import crud
    login(client)
    _add(client, direction="spent", why="auto fare", account="GPay/Bank")
    _add(client, direction="out", why="petrol for Muthu", person="Muthu")
    page = client.get("/day/2025-01-05").text
    assert "Spent (cash)" in page and "Sent" in page
    rows = {r["note"]: r for r in crud.list_transactions(db, dt.date(2025, 1, 5))}
    assert rows["auto fare"]["account"] == "Cash"
    assert rows["petrol for Muthu"]["account"] == "GPay/Bank"
    assert rows["auto fare"]["category"] == "travel"      # guessed from "Why?"


def test_other_account_is_created_and_reused(client, db):
    import crud
    login(client)
    _add(client, account="__other__", account_other="Paytm Wallet", why="recharge")
    _add(client, account="__other__", account_other="paytm wallet", why="snack")
    names = [a.name for a in crud.list_accounts(db)]
    assert names.count("Paytm Wallet") == 1 and len(names) == 4
    r = _add(client, account="__other__", account_other="  ", why="x")
    assert "Type+the+name" in r.headers["location"] or "Type%20the%20name" in r.headers["location"]


def test_trash_is_private_and_can_delete_forever(client, db):
    login(client)
    _add(client, amount="111", why="secret thing", person="Hidden Person")
    _add(client, amount="222", why="other secret", person="Someone Else")
    client.post("/delete/1", data={"back": "/day/2025-01-05"})
    client.post("/delete/2", data={"back": "/day/2025-01-05"})
    page = client.get("/trash").text
    for secret in ("secret thing", "Hidden Person", "other secret", "Someone Else", "2025"):
        assert secret not in page
    assert "111.00" in page and "222.00" in page

    client.post("/trash/1/forever")
    page = client.get("/trash").text
    assert "111.00" not in page and "222.00" in page
    client.post("/trash/empty")
    assert "Trash is empty" in client.get("/trash").text
    assert "secret thing" not in client.get("/export.csv").text


def test_forever_only_works_on_trashed_rows(client, db):
    import crud
    login(client)
    _add(client, amount="5", why="live row")
    client.post("/trash/1/forever")                 # not in trash: must be ignored
    assert len(crud.list_transactions(db, dt.date(2025, 1, 5))) == 1


def test_day_note_and_journal(client):
    login(client)
    client.post("/note", data={"day": "2025-01-25", "text": "Won the match in the last over."})
    assert "Won the match" in client.get("/day/2025-01-25").text
    assert "Won the match" in client.get("/journal").text
    assert "Won the match" in client.get("/journal?q=last+over").text
    assert "Won the match" not in client.get("/journal?q=zzz").text
    client.post("/note", data={"day": "2025-01-25", "text": "  "})       # blank removes it
    assert "Won the match" not in client.get("/journal").text


def test_split_payment_end_to_end(client, db):
    import balance
    import crud
    from sqlalchemy import select
    from models import Account
    login(client)
    client.post("/balance", data={"day": "2025-01-04", "account_id": 1, "actual": "1000"})
    _add(client, day="2025-01-05", amount="700", person="Shankar", why="drinks", mine="160")

    rows = crud.list_transactions(db, dt.date(2025, 1, 5))
    assert sorted((str(r["amount"]), r["person"]) for r in rows) == [("160.00", None), ("540.00", "Shankar")]
    assert rows[0]["group_id"] is not None and rows[0]["group_id"] == rows[1]["group_id"]

    gpay = db.scalar(select(Account).where(Account.name == "GPay/Bank"))
    assert str(balance.day_check(db, gpay, dt.date(2025, 1, 5))["computed"]) == "300.00"   # 1000 - 700

    ledger = {p["name"]: p for p in crud.people_ledger(db)}
    assert str(ledger["Shankar"]["out"]) == "540.00"
    month = crud.month_summary(db, 2025, 1)["totals"]
    assert str(month["out_mine"]) == "160.00" and str(month["out_others"]) == "540.00"

    page = client.get("/day/2025-01-05").text
    assert page.count("split") >= 2 and "me 160.00" in page and "others 540.00" in page

    # deleting one half moves the whole payment to the trash, as one amount
    client.post("/delete/1", data={"back": "/day/2025-01-05"})
    assert crud.list_transactions(db, dt.date(2025, 1, 5)) == []
    assert crud.list_trash(db) == [{"id": crud.list_trash(db)[0]["id"], "amount": crud.list_trash(db)[0]["amount"]}]
    assert str(crud.list_trash(db)[0]["amount"]) == "700.00"
    client.post("/restore/1")
    assert len(crud.list_transactions(db, dt.date(2025, 1, 5))) == 2

    client.post("/delete/2", data={"back": "/"})
    client.post("/trash/1/forever")
    assert crud.list_trash(db) == []
    assert crud.list_transactions(db, dt.date(2025, 1, 5)) == []


def test_split_validation(client, db):
    login(client)
    r = _add(client, amount="100", person="Bharath", mine="100")
    assert "smaller" in r.headers["location"]
    r = _add(client, amount="100", person="", mine="40")
    assert "Who" in r.headers["location"]
    r = _add(client, amount="100", direction="in", person="Bharath", mine="40")
    assert "Splitting" in r.headers["location"]
    import crud
    assert crud.list_transactions(db, dt.date(2025, 1, 5)) == []


def test_split_works_for_cash_spent(client, db):
    import crud
    login(client)
    _add(client, direction="spent", amount="50", person="Bharath", why="bhel poori", mine="35")
    rows = crud.list_transactions(db, dt.date(2025, 1, 5))
    assert {r["account"] for r in rows} == {"Cash"}
    assert sorted(str(r["amount"]) for r in rows) == ["15.00", "35.00"]


def test_login_is_throttled_after_five_failures(client):
    for _ in range(5):
        client.post("/login", data={"password": "nope"}, follow_redirects=False)
    r = client.post("/login", data={"password": "test-password"}, follow_redirects=False)
    assert "Too+many" in r.headers["location"]
    assert client.get("/day/2025-01-05", follow_redirects=False).status_code == 303   # still logged out


def test_public_url_hardening(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert "Disallow: /" in client.get("/robots.txt").text
    r = client.get("/login")
    assert r.headers["x-robots-tag"] == "noindex, nofollow"
    assert r.headers["cache-control"] == "no-store"
    assert "no-store" not in client.get("/static/css/app.css").headers.get("cache-control", "")


def test_person_page_lists_only_that_persons_entries(client, db):
    import crud
    login(client)
    _add(client, amount="30", person="Bharath", why="petrol bunk")
    _add(client, amount="500", direction="in", person="Bharath", why="sent back")
    _add(client, amount="40", direction="none", person="Bharath", why="omelette he paid")
    _add(client, amount="99", person="Muthu", why="muthu only thing")
    bharath = [p for p in crud.people_ledger(db) if p["name"] == "Bharath"][0]

    people_page = client.get("/people").text
    assert f'href="/people/{bharath["id"]}"' in people_page

    page = client.get(f"/people/{bharath['id']}").text
    assert "petrol bunk" in page and "sent back" in page and "omelette he paid" in page
    assert "muthu only thing" not in page
    assert "470.00" in page                       # net: 500 in - 30 out
    assert client.get("/people/9999").status_code == 404


def test_first_saved_balance_is_a_starting_point_not_an_error(client):
    login(client)
    client.post("/balance", data={"day": "2025-01-01", "account_id": 1, "actual": "11459.61"})
    page = client.get("/day/2025-01-01").text
    assert "starting balance" in page and "off by" not in page and "/fix" not in page


def test_fix_difference_adds_unlisted_credit_or_debit(client, db):
    import crud
    login(client)
    client.post("/balance", data={"day": "2025-01-01", "account_id": 1, "actual": "1000"})
    client.post("/balance", data={"day": "2025-01-02", "account_id": 1, "actual": "1001"})   # 1 missing credit
    assert "unlisted bank credit" in client.get("/day/2025-01-02").text
    client.post("/fix", data={"day": "2025-01-02", "account_id": 1})
    page = client.get("/day/2025-01-02").text
    assert "matches" in page and "Unlisted bank credit (to check)" in page

    client.post("/balance", data={"day": "2025-01-03", "account_id": 1, "actual": "950"})     # 51 missing debit
    client.post("/fix", data={"day": "2025-01-03", "account_id": 1})
    assert "Unlisted bank debit (to check)" in client.get("/day/2025-01-03").text
    client.post("/fix", data={"day": "2025-01-03", "account_id": 1})                          # already matches: no-op
    assert len(crud.list_unlisted(db)) == 2

    listed = client.get("/unlisted").text
    assert "Unlisted bank credit" in listed and "Unlisted bank debit" in listed
    assert "To check (2)" in client.get("/month/2025-01").text


def test_mobile_layout_guards_stay_in_place(client):
    login(client)
    css = client.get("/static/css/app.css").text
    for needle in [".entries { grid-template-columns: minmax(0, 1fr); }",
                   ".form-grid { grid-template-columns: minmax(0, 1fr); }",
                   ".stats { grid-template-columns: repeat(3, minmax(0, 1fr)); }",
                   "view-transition-name: dock"]:
        assert needle in css, needle
    html = client.get("/").text
    page = client.get("/day/2025-01-05").text
    assert "maximum-scale=1" in page and 'aria-current="page"' in page


def test_app_is_installable_on_a_phone(client):
    import json
    manifest = json.loads(client.get("/static/manifest.webmanifest").text)
    sizes = {(i["sizes"], i.get("purpose")) for i in manifest["icons"]}
    assert ("192x192", "any") in sizes and ("512x512", "any") in sizes and ("512x512", "maskable") in sizes
    assert manifest["display"] == "standalone" and manifest["start_url"] == "/"
    for icon in manifest["icons"]:
        assert client.get(icon["src"]).headers["content-type"] == "image/png"

    sw = client.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.headers["content-type"]
    assert "fetch" in sw.text and "waking" in client.get("/static/offline.html").text.lower()
    assert "data-install" in client.get("/login").text         # install button exists (hidden until Chrome allows it)
