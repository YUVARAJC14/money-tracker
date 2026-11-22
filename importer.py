"""CSV import and export. One format for backups, restores and moving old notes in.

Columns: date, direction, amount, account, person, category, note
direction:
  sent     money you sent to someone by UPI/bank (same as "out"); account defaults to GPay/Bank
  spent    real cash you spent for yourself (always the Cash account)
  received money that came in (same as "in")
  paid     someone else paid for you (same as "none"); no account
  balance  your real end-of-day balance for an account (value goes in the amount column)
  note     what happened that day (text goes in the note column, no amount needed)
"""
import csv
import datetime as dt
import io
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

import balance
import crud
from models import Account, DayBalance, DayNote, Person, Transaction

HEADER = ["date", "direction", "amount", "account", "person", "category", "note"]
DIRECTIONS = {"in", "out", "none", "balance", "note"}
ALIASES = {"sent": "out", "spent": "out", "received": "in", "paid": "none"}
DEFAULT_ACCOUNT = "GPay/Bank"
CASH = "Cash"
ZERO = Decimal("0.00")
TEMPLATE = (
    "date,direction,amount,account,person,category,note\n"
    "2025-01-02,received,300,GPay/Bank,Sudharsan,,Drinks money\n"
    "2025-01-02,spent,20,,,,Auto fare\n"
    "2025-01-02,paid,50,,Bharath,,Bread omelette he paid for me\n"
    "2025-01-02,balance,11759.61,GPay/Bank,,,End of day balance\n"
    "2025-01-02,note,,,,,Went to the ground and watched the match\n"
)


@dataclass
class Row:
    line: int
    date: dt.date
    direction: str
    amount: Decimal
    account: str | None
    person: str | None
    category: str
    note: str | None


def _get(raw: dict, key: str) -> str:
    value = raw.get(key)
    return value.strip() if isinstance(value, str) else ""


def _parse_row(line: int, raw: dict) -> Row:
    try:
        day = dt.date.fromisoformat(_get(raw, "date"))
    except ValueError:
        raise ValueError("date must look like 2025-01-31")
    word = _get(raw, "direction").lower()
    direction = ALIASES.get(word, word)
    if direction not in DIRECTIONS:
        raise ValueError("direction must be sent, spent, received, paid, balance or note")

    if direction == "note":
        text = _get(raw, "note")
        if not text:
            raise ValueError("a note row needs text in the note column")
        if len(text) > crud.MAX_NOTE:
            raise ValueError("note is too long")
        return Row(line, day, "note", ZERO, None, None, "other", text)

    try:
        amount = Decimal(_get(raw, "amount").replace(",", ""))
    except InvalidOperation:
        raise ValueError("amount is not a number")
    if not amount.is_finite():
        raise ValueError("amount is not a number")
    if direction != "balance" and amount <= 0:
        raise ValueError("amount must be greater than zero")

    if direction == "none":
        account = None
    elif word == "spent":
        account = CASH
    else:
        account = _get(raw, "account") or DEFAULT_ACCOUNT
    if account and len(account) > 50:
        raise ValueError("account name is too long")

    person = _get(raw, "person") or None
    note = _get(raw, "note") or None
    if person and len(person) > 100:
        raise ValueError("person name is too long")
    if note and len(note) > 500:
        raise ValueError("note is longer than 500 characters")
    category = _get(raw, "category").lower()
    if direction != "balance" and (category not in crud.CATEGORIES or category == "other"):
        category = crud.guess_category(note)
    return Row(line, day, direction, amount.quantize(Decimal("0.01")), account, person, category, note)


def parse_csv(text: str) -> tuple[list[Row], list[str]]:
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if reader.fieldnames is None:
        return [], ["The file is empty."]
    reader.fieldnames = [f.strip().lower() for f in reader.fieldnames]
    missing = [c for c in ("date", "direction") if c not in reader.fieldnames]
    if missing:
        return [], [f"Missing column(s): {', '.join(missing)}. Expected: {', '.join(HEADER)}"]
    rows, errors = [], []
    for line, raw in enumerate(reader, start=2):
        if not any(v.strip() for v in raw.values() if isinstance(v, str)):
            continue
        try:
            rows.append(_parse_row(line, raw))
        except ValueError as err:
            errors.append(f"Line {line}: {err}")
    if not rows and not errors:
        errors.append("No rows found in the file.")
    return rows, errors


def _key(day, direction, amount, account_id, person_id, note):
    return (day, direction, Decimal(str(amount)).quantize(Decimal("0.01")),
            account_id, person_id, note or None)


def apply_rows(db: Session, rows: list[Row]) -> dict:
    """Add rows to the session (flush only; the caller commits or rolls back).
    Rows that already exist are skipped, so importing the same file twice is safe.
    Repeated identical rows inside one file are all kept (two 20-rupee autos in a day).
    Unknown account names are created, so "Other" accounts come along with the data."""
    accounts = {a.name.lower(): a.id for a in crud.list_accounts(db)}
    new_accounts = []
    for name in sorted({r.account for r in rows if r.account}):
        if name.lower() not in accounts:
            account = Account(name=name)
            db.add(account)
            db.flush()
            accounts[name.lower()] = account.id
            new_accounts.append(name)

    people = {p.name.lower(): p.id for p in db.scalars(select(Person))}
    first, last = min(r.date for r in rows), max(r.date for r in rows)
    existing = Counter(
        _key(*rec) for rec in db.execute(
            select(Transaction.date, Transaction.direction, Transaction.amount,
                   Transaction.account_id, Transaction.person_id, Transaction.note)
            .where(Transaction.deleted_at.is_(None),
                   Transaction.date >= first, Transaction.date <= last)
        )
    )
    balances = {(b.date, b.account_id): b for b in db.scalars(select(DayBalance))}
    notes = {n.date: n for n in db.scalars(
        select(DayNote).where(DayNote.date >= first, DayNote.date <= last))}

    stats: Counter = Counter()
    for r in rows:
        if r.direction == "note":
            current = notes.get(r.date)
            if current is None:
                new = DayNote(date=r.date, text=r.note)
                db.add(new)
                notes[r.date] = new
                stats["notes_added"] += 1
            elif r.note in current.text:
                stats["notes_skipped"] += 1
            else:
                current.text = f"{current.text}\n{r.note}"
                stats["notes_updated"] += 1
            continue

        account_id = accounts[r.account.lower()] if r.account else None
        if r.direction == "balance":
            slot = (r.date, account_id)
            if slot in balances:
                balances[slot].actual_balance = r.amount
                stats["balances_updated"] += 1
            else:
                new = DayBalance(date=r.date, account_id=account_id, actual_balance=r.amount)
                db.add(new)
                balances[slot] = new
                stats["balances_added"] += 1
            continue

        person_id = None
        if r.person:
            person_id = people.get(r.person.lower())
            if person_id is None:
                person = Person(name=r.person)
                db.add(person)
                db.flush()
                person_id = people[r.person.lower()] = person.id

        key = _key(r.date, r.direction, r.amount, account_id, person_id, r.note)
        if existing[key] > 0:
            existing[key] -= 1
            stats["skipped"] += 1
            continue
        db.add(Transaction(date=r.date, amount=r.amount, direction=r.direction,
                           account_id=account_id, person_id=person_id,
                           category=r.category, note=r.note))
        stats["added"] += 1

    db.flush()
    return {"errors": [], "stats": dict(stats), "first": first, "last": last,
            "new_accounts": new_accounts}


def find_mismatches(db: Session) -> list[dict]:
    """Days whose computed balance does not match the saved actual balance."""
    found = []
    for account in crud.list_accounts(db):
        for check in balance.all_checks(db, account):
            if not check["is_first"] and check["diff"] != 0:
                found.append({**check, "account": account.name})
    return sorted(found, key=lambda c: c["date"])


def export_csv_text(db: Session) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(HEADER)
    for r in crud.export_rows(db):
        writer.writerow([r["date"], r["direction"], r["amount"], r["account"] or "",
                         r["person"] or "", r["category"], r["note"] or ""])
    stmt = (
        select(DayBalance.date, DayBalance.actual_balance, Account.name)
        .join(Account, DayBalance.account_id == Account.id)
        .order_by(DayBalance.date)
    )
    for day, amount, account in db.execute(stmt):
        writer.writerow([day, "balance", amount, account, "", "", ""])
    for note in db.scalars(select(DayNote).order_by(DayNote.date)):
        writer.writerow([note.date, "note", "", "", "", "", note.text])
    return buf.getvalue()
