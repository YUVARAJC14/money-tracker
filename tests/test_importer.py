import datetime as dt
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import crud
import importer
import main
from models import Transaction

GOOD = """date,direction,amount,account,person,category,note
2025-01-01,balance,1000,GPay/Bank,,,start
2025-01-02,in,300,GPay/Bank,Sudharsan,friends,drinks
2025-01-02,out,20,Cash,,travel,auto
2025-01-02,out,20,Cash,,travel,auto
2025-01-02,none,50,,Bharath,food,omelette
2025-01-02,balance,1301,GPay/Bank,,,wrong by one
"""


def test_parse_reports_line_numbers():
    rows, errors = importer.parse_csv(
        "date,direction,amount\n2025-13-01,in,5\n2025-01-01,sideways,5\n2025-01-01,in,abc\n2025-01-01,out,-4\n")
    assert rows == [] and len(errors) == 4
    assert errors[0].startswith("Line 2:")


def test_missing_columns_and_empty_file():
    assert importer.parse_csv("foo,bar\n1,2\n")[1][0].startswith("Missing column")
    assert importer.parse_csv("")[1] == ["The file is empty."]


def test_apply_finds_mismatch_and_keeps_repeated_rows(db):
    rows, errors = importer.parse_csv(GOOD)
    assert not errors
    result = importer.apply_rows(db, rows)
    assert result["stats"]["added"] == 4          # both identical autos are kept
    assert result["stats"]["balances_added"] == 2
    found = importer.find_mismatches(db)
    assert len(found) == 1
    assert found[0]["date"] == dt.date(2025, 1, 2) and found[0]["diff"] == Decimal("1")


def test_importing_twice_is_safe(db):
    rows, _ = importer.parse_csv(GOOD)
    importer.apply_rows(db, rows)
    db.commit()
    again = importer.apply_rows(db, rows)
    assert again["stats"]["skipped"] == 4 and "added" not in again["stats"]
    assert len(list(db.scalars(select(Transaction)))) == 4


def test_unknown_account_is_created(db):
    rows, _ = importer.parse_csv("date,direction,amount,account\n2025-01-01,in,5,Piggy bank\n")
    result = importer.apply_rows(db, rows)
    assert result["new_accounts"] == ["Piggy bank"]


VOCAB = """date,direction,amount,account,person,category,note
2025-01-02,sent,100,,Bharath,,petrol
2025-01-02,spent,20,GPay/Bank,,,auto fare
2025-01-02,received,300,,Sudharsan,,drinks money
2025-01-02,paid,50,,Bharath,,bread omelette
2025-01-02,note,,,,,Went to the ground and watched the match
2025-01-02,note,,,,,Played cricket in the evening
"""


def test_sent_spent_received_paid_and_notes(db):
    import crud
    rows, errors = importer.parse_csv(VOCAB)
    assert not errors
    importer.apply_rows(db, rows)
    db.commit()
    by_note = {r["note"]: r for r in crud.list_transactions(db, dt.date(2025, 1, 2))}
    assert by_note["petrol"]["account"] == "GPay/Bank" and by_note["petrol"]["direction"] == "out"
    assert by_note["auto fare"]["account"] == "Cash"           # spent is always cash
    assert by_note["auto fare"]["category"] == "travel"
    assert by_note["drinks money"]["direction"] == "in"
    assert by_note["bread omelette"]["direction"] == "none" and by_note["bread omelette"]["account"] is None
    text = crud.get_day_note(db, dt.date(2025, 1, 2))
    assert "watched the match" in text and "Played cricket" in text


def test_notes_import_twice_and_round_trip(db):
    import crud
    rows, _ = importer.parse_csv(VOCAB)
    importer.apply_rows(db, rows)
    db.commit()
    again = importer.apply_rows(db, rows)
    assert again["stats"].get("notes_skipped") == 2 and "notes_added" not in again["stats"]
    exported = importer.export_csv_text(db)
    assert "watched the match" in exported
    rows2, errors = importer.parse_csv(exported)
    assert not errors
    result = importer.apply_rows(db, rows2)
    assert "added" not in result["stats"] and "notes_updated" not in result["stats"]


def test_export_then_import_round_trip(db):
    rows, _ = importer.parse_csv(GOOD)
    importer.apply_rows(db, rows)
    db.commit()
    exported = importer.export_csv_text(db)
    again, errors = importer.parse_csv(exported)
    assert not errors
    result = importer.apply_rows(db, again)
    assert "added" not in result["stats"]


@pytest.fixture()
def client(db):
    with TestClient(main.app) as c:
        c.post("/login", data={"password": "test-password"})
        yield c


def test_preview_then_confirm_flow(client, db):
    page = client.post("/import/preview", data={"csv_text": GOOD})
    assert page.status_code == 200
    assert "Preview" in page.text and "02 Jan 2025" in page.text   # the mismatched day
    assert db.scalar(select(Transaction)) is None                    # nothing saved by a preview

    r = client.post("/import/confirm", data={"csv_text": GOOD}, follow_redirects=False)
    assert r.headers["location"] == "/import?imported=4&skipped=0"
    assert len(crud.list_transactions(db, dt.date(2025, 1, 2))) == 4

    day = client.get("/day/2025-01-02").text
    assert "off by" in day


def test_bad_file_shows_errors(client):
    page = client.post("/import/preview", data={"csv_text": "date,direction,amount\nx,in,5\n"})
    assert "Fix these first" in page.text and "Line 2" in page.text
    assert client.get("/import").status_code == 200
    assert client.get("/import/template.csv").status_code == 200
