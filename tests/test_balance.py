"""Tests built from the real January notes: the daily balance is the checksum."""
import datetime as dt
from decimal import Decimal

import pytest
from sqlalchemy import select

import balance
import crud
from models import Account

GPAY = "GPay/Bank"


def d(day):
    return dt.date(2026, 1, day)


def add(db, day, amount, direction, person=None, note=None):
    crud.add_transaction(
        db, date=d(day), amount=amount, direction=direction,
        account_name=GPAY if direction != "none" else None,
        person_name=person, note=note,
    )


def check(db, day):
    acct = db.scalar(select(Account).where(Account.name == GPAY))
    return balance.day_check(db, acct, d(day))


def save_actual(db, day, amount):
    acct = db.scalar(select(Account).where(Account.name == GPAY))
    crud.set_actual_balance(db, d(day), acct.id, amount)
    db.commit()


def test_computed_balance_formula():
    assert balance.computed_balance(Decimal("100"), Decimal("30"), Decimal("10")) == Decimal("120")


def test_jan2_and_jan3_match_real_notes(db):
    save_actual(db, 1, "11459.61")
    add(db, 2, "300", "in", "Sudharsan", "drinks money")
    save_actual(db, 2, "11759.61")
    assert check(db, 2).get("diff") == Decimal("0")

    # Jan 3: Muthu +30, sent 30 for petrol, 10 gold, 30 to Bharath, Sudharsan +300
    add(db, 3, "30", "in", "Muthu")
    add(db, 3, "30", "out", "Muthu", "petrol")
    add(db, 3, "10", "out", None, "aura gold")
    add(db, 3, "30", "out", "Bharath")
    add(db, 3, "300", "in", "Sudharsan")
    # Bharath paid for me: must NOT change the balance
    add(db, 3, "40", "none", "Bharath", "biriyani")
    add(db, 3, "20", "none", "Bharath", "lemon tea")
    add(db, 3, "50", "none", "Bharath", "bread omelette")
    save_actual(db, 3, "12019.61")

    c = check(db, 3)
    assert c["computed"] == Decimal("12019.61")
    assert c["diff"] == Decimal("0")


def test_mismatch_is_reported(db):
    save_actual(db, 1, "1000")
    add(db, 2, "100", "out")
    save_actual(db, 2, "850")  # real balance is lower: an entry is missing
    c = check(db, 2)
    assert c["computed"] == Decimal("900")
    assert c["diff"] == Decimal("-50")


def test_chain_works_across_days_with_no_saved_balance(db):
    save_actual(db, 4, "12020.61")
    # Jan 5 nothing, Jan 6 balance "remains same", Jan 8 has entries
    add(db, 8, "500", "in", "Raja")
    add(db, 8, "496", "out", None, "delivery")
    c = check(db, 8)
    assert c["opening"] == Decimal("12020.61")
    assert c["computed"] == Decimal("12024.61")


def test_soft_deleted_rows_are_ignored_and_restorable(db):
    save_actual(db, 1, "1000")
    txn = crud.add_transaction(db, date=d(2), amount="100", direction="out", account_name=GPAY)
    db.commit()
    assert check(db, 2)["computed"] == Decimal("900")

    assert crud.soft_delete(db, txn.id) is True
    db.commit()
    assert check(db, 2)["computed"] == Decimal("1000")
    assert crud.list_transactions(db, d(2)) == []
    assert len(crud.list_trash(db)) == 1

    assert crud.restore(db, txn.id) is True
    db.commit()
    assert check(db, 2)["computed"] == Decimal("900")


def test_validation(db):
    with pytest.raises(ValueError):
        crud.add_transaction(db, date=d(2), amount="abc", direction="out", account_name=GPAY)
    with pytest.raises(ValueError):
        crud.add_transaction(db, date=d(2), amount="-5", direction="out", account_name=GPAY)
    with pytest.raises(ValueError):
        crud.add_transaction(db, date=d(2), amount="5", direction="banana", account_name=GPAY)
    with pytest.raises(ValueError):
        crud.add_transaction(db, date=d(2), amount="5", direction="out", account_name=None)


def test_money_is_exact_decimal(db):
    t = crud.add_transaction(db, date=d(2), amount="0.1", direction="out", account_name=GPAY)
    t2 = crud.add_transaction(db, date=d(2), amount="0.2", direction="out", account_name=GPAY)
    db.commit()
    assert check(db, 2)["total_out"] == Decimal("0.30")


def test_people_ledger_and_month_summary(db):
    add(db, 3, "30", "in", "Muthu")
    add(db, 3, "30", "out", "Muthu")
    add(db, 3, "40", "none", "Bharath")
    add(db, 3, "30", "out", "Bharath")
    db.commit()
    ledger = {p["name"]: p for p in crud.people_ledger(db)}
    assert ledger["Muthu"]["net"] == Decimal("0")
    assert ledger["Bharath"]["none"] == Decimal("40")
    assert ledger["Bharath"]["net"] == Decimal("-30")

    summary = crud.month_summary(db, 2026, 1)
    assert summary["totals"]["out"] == Decimal("60")
    assert summary["totals"]["in"] == Decimal("30")
    assert summary["totals"]["none"] == Decimal("40")
