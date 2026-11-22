"""All database reads and writes live here. Routes never write SQL directly."""
import datetime as dt
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from models import Account, DayBalance, DayNote, Person, Transaction

DIRECTIONS = ("in", "out", "none")
CATEGORIES = [
    "food", "travel", "movies", "shopping", "recharge", "medical",
    "gym", "sports", "loans", "family", "friends", "other",
]
ZERO = Decimal("0.00")


def _dec(value) -> Decimal:
    """Turn whatever the database returns (None, float, Decimal) into a Decimal."""
    if value is None:
        return ZERO
    return Decimal(str(value))


def parse_amount(raw) -> Decimal:
    try:
        value = Decimal(str(raw).replace(",", "").strip())
    except InvalidOperation:
        raise ValueError("Amount must be a number")
    if not value.is_finite() or value <= 0:
        raise ValueError("Amount must be greater than zero")
    return value.quantize(Decimal("0.01"))


KEYWORDS = {
    "movies": ["movie", "ticket", "bookmyshow", "theatre", "cinema"],
    "recharge": ["recharge", "spotify", "subscription", "netflix", "data pack"],
    "medical": ["medicine", "medical", "hospital", "doctor", "tablet", "pharmacy"],
    "gym": ["gym"],
    "loans": ["loan", "emi", "mpokket", "cred ", "interest"],
    "sports": ["match", "bet", "cricket", "won ", "lost ", "turf"],
    "travel": ["auto", "bus", "petrol", "fuel", "parking", "cab", "uber", "ola", "bike", "train"],
    "food": ["tea", "coffee", "biriyani", "biryani", "rice", "omelette", "snack", "lunch", "dinner",
             "breakfast", "soup", "shawarma", "burger", "samosa", "juice", "chicken", "beef",
             "food", "bhel", "sambar", "meal", "cake", "swiggy", "zomato", "instamart"],
    "shopping": ["shirt", "dress", "bag", "shoe", "shop", "buy", "bought", "grocer", "flour", "tools"],
    "family": ["mom", "dad", "amma", "appa", "thatha", "paati", "home"],
}


def guess_category(text: str | None) -> str:
    """Pick a category from the 'Why?' text so you never have to choose one."""
    if not text:
        return "other"
    lowered = f" {text.lower()} "
    for category, words in KEYWORDS.items():
        if any(w in lowered for w in words):
            return category
    return "other"


# ---------- accounts and people ----------

def get_or_create_account(db: Session, name: str) -> Account:
    name = name.strip()
    if not name:
        raise ValueError("Type the name of the account or app")
    if len(name) > 50:
        raise ValueError("Account name is too long")
    for existing in db.scalars(select(Account)):
        if existing.name.lower() == name.lower():
            return existing
    account = Account(name=name)
    db.add(account)
    db.flush()
    return account



def list_accounts(db: Session) -> list[Account]:
    return list(db.scalars(select(Account).order_by(Account.id)))


def list_people_names(db: Session) -> list[str]:
    return list(db.scalars(select(Person.name).order_by(Person.name)))


def get_or_create_person(db: Session, name: str) -> Person:
    name = name.strip()
    person = db.scalar(select(Person).where(Person.name == name))
    if person is None:
        person = Person(name=name)
        db.add(person)
        db.flush()
    return person


# ---------- transactions ----------

def add_transaction(
    db: Session, *, date: dt.date, amount, direction: str,
    account_name: str | None = None, person_name: str | None = None,
    category: str | None = None, note: str | None = None,
    group_id: int | None = None,
) -> Transaction:
    if direction not in DIRECTIONS:
        raise ValueError("Direction must be in, out or none")
    amount = parse_amount(amount)

    account = None
    if direction != "none":
        account = db.scalar(select(Account).where(Account.name == account_name))
        if account is None:
            raise ValueError("Pick an account")

    person = None
    if person_name and person_name.strip():
        person = get_or_create_person(db, person_name)

    note = (note or "").strip() or None
    if category not in CATEGORIES or category == "other":
        category = guess_category(note)

    txn = Transaction(
        date=date,
        amount=amount,
        direction=direction,
        account_id=account.id if account else None,
        person_id=person.id if person else None,
        category=category,
        note=note,
        group_id=group_id,
    )
    db.add(txn)
    db.flush()
    return txn


def next_group_id(db: Session) -> int:
    return int(db.scalar(select(func.coalesce(func.max(Transaction.group_id), 0))) or 0) + 1


def add_split(
    db: Session, *, date: dt.date, total, mine, direction: str = "out",
    account_name: str | None, person_name: str | None,
    category: str | None = None, note: str | None = None,
) -> list[Transaction]:
    """One payment, two parts: `mine` is for me, the rest is for `person_name`.
    Stored as two linked rows (same group_id), so the balance check still sees
    the full payment and the People page sees only the other person's part."""
    if direction != "out":
        raise ValueError("Splitting only works for Sent or Spent")
    total, mine = parse_amount(total), parse_amount(mine)
    if not (person_name and person_name.strip()):
        raise ValueError("Who was the rest for? Fill in the Who? box")
    if mine >= total:
        raise ValueError("My part must be smaller than the total. Leave it empty if it was all yours")
    group = next_group_id(db)
    first = add_transaction(db, date=date, amount=mine, direction="out",
                            account_name=account_name, person_name=None,
                            category=category, note=note, group_id=group)
    second = add_transaction(db, date=date, amount=total - mine, direction="out",
                             account_name=account_name, person_name=person_name,
                             category=category, note=note, group_id=group)
    return [first, second]


def _label(direction: str, account_name: str | None) -> str:
    if direction == "in":
        return "Received"
    if direction == "none":
        return "Paid for me"
    return "Spent (cash)" if account_name == "Cash" else "Sent"


def _txn_dict(txn, person_name, account_name) -> dict:
    return {
        "label": _label(txn.direction, account_name),
        "group_id": txn.group_id,
        "id": txn.id, "date": txn.date, "amount": txn.amount,
        "direction": txn.direction, "category": txn.category,
        "note": txn.note, "person": person_name, "account": account_name,
        "deleted_at": txn.deleted_at,
    }


def _joined_select():
    return (
        select(Transaction, Person.name, Account.name)
        .outerjoin(Person, Transaction.person_id == Person.id)
        .outerjoin(Account, Transaction.account_id == Account.id)
    )


def list_transactions(db: Session, on_date: dt.date) -> list[dict]:
    stmt = (
        _joined_select()
        .where(Transaction.date == on_date, Transaction.deleted_at.is_(None))
        .order_by(Transaction.id)
    )
    return [_txn_dict(t, p, a) for t, p, a in db.execute(stmt)]


def _group_rows(db: Session, txn: Transaction, deleted: bool) -> list[Transaction]:
    """The row itself, or every row of its split group in the same state."""
    if txn.group_id is None:
        return [txn]
    flag = Transaction.deleted_at.is_not(None) if deleted else Transaction.deleted_at.is_(None)
    return list(db.scalars(select(Transaction).where(Transaction.group_id == txn.group_id, flag)))


def list_trash(db: Session) -> list[dict]:
    """Privacy: the trash only ever exposes the amount, never who, why or when.
    A split payment shows as one item with the combined amount."""
    stmt = (
        select(Transaction.id, Transaction.amount, Transaction.group_id)
        .where(Transaction.deleted_at.is_not(None))
        .order_by(Transaction.deleted_at.desc(), Transaction.id)
    )
    items, seen = [], {}
    for txn_id, amount, group in db.execute(stmt):
        if group is not None and group in seen:
            seen[group]["amount"] += _dec(amount)
            continue
        item = {"id": txn_id, "amount": _dec(amount)}
        items.append(item)
        if group is not None:
            seen[group] = item
    return items


def delete_forever(db: Session, txn_id: int) -> bool:
    """Permanent delete. Only works on rows that are already in the trash."""
    txn = db.get(Transaction, txn_id)
    if txn is None or txn.deleted_at is None:
        return False
    for row in _group_rows(db, txn, deleted=True):
        db.delete(row)
    return True


def empty_trash(db: Session) -> int:
    rows = list(db.scalars(select(Transaction).where(Transaction.deleted_at.is_not(None))))
    for txn in rows:
        db.delete(txn)
    return len(rows)


def soft_delete(db: Session, txn_id: int) -> bool:
    txn = db.get(Transaction, txn_id)
    if txn is None or txn.deleted_at is not None:
        return False
    now = dt.datetime.now()
    for row in _group_rows(db, txn, deleted=False):
        row.deleted_at = now
    return True


def restore(db: Session, txn_id: int) -> bool:
    txn = db.get(Transaction, txn_id)
    if txn is None or txn.deleted_at is None:
        return False
    for row in _group_rows(db, txn, deleted=True):
        row.deleted_at = None
    return True


# ---------- actual end-of-day balances ----------

def set_actual_balance(db: Session, on_date: dt.date, account_id: int, amount):
    """Save the real balance for a day. Blank amount removes the saved value."""
    row = db.scalar(
        select(DayBalance).where(
            DayBalance.date == on_date, DayBalance.account_id == account_id
        )
    )
    if amount is None or str(amount).strip() == "":
        if row is not None:
            db.delete(row)
        return
    try:
        value = Decimal(str(amount).replace(",", "").strip()).quantize(Decimal("0.01"))
    except InvalidOperation:
        raise ValueError("Balance must be a number")
    if row is None:
        db.add(DayBalance(date=on_date, account_id=account_id, actual_balance=value))
    else:
        row.actual_balance = value


# ---------- reports ----------

def people_ledger(db: Session) -> list[dict]:
    stmt = (
        select(Person.id, Person.name, Transaction.direction, func.sum(Transaction.amount),
               func.count(Transaction.id))
        .join(Person, Transaction.person_id == Person.id)
        .where(Transaction.deleted_at.is_(None))
        .group_by(Person.id, Person.name, Transaction.direction)
    )
    ledger: dict[str, dict] = {}
    for person_id, name, direction, total, count in db.execute(stmt):
        entry = ledger.setdefault(
            name, {"id": person_id, "name": name, "in": ZERO, "out": ZERO, "none": ZERO, "count": 0}
        )
        entry[direction] = _dec(total)
        entry["count"] += count
    for entry in ledger.values():
        entry["net"] = entry["in"] - entry["out"]
        entry["hue"] = sum(ord(ch) for ch in entry["name"]) * 37 % 360
        entry["initial"] = entry["name"][:1].upper()
    return sorted(ledger.values(), key=lambda e: abs(e["net"]), reverse=True)


def month_summary(db: Session, year: int, month: int) -> dict:
    first = dt.date(year, month, 1)
    nxt = dt.date(year + (month == 12), month % 12 + 1, 1)
    stmt = (
        select(Transaction.category, Transaction.direction,
               func.sum(Transaction.amount), func.count(Transaction.id))
        .where(Transaction.date >= first, Transaction.date < nxt,
               Transaction.deleted_at.is_(None))
        .group_by(Transaction.category, Transaction.direction)
    )
    cats: dict[str, dict] = {}
    for category, direction, total, count in db.execute(stmt):
        row = cats.setdefault(
            category, {"category": category, "in": ZERO, "out": ZERO, "none": ZERO, "count": 0}
        )
        row[direction] = _dec(total)
        row["count"] += count
    rows = sorted(cats.values(), key=lambda r: r["out"], reverse=True)
    biggest = max((r["out"] for r in rows), default=ZERO)
    for r in rows:
        r["pct"] = float(r["out"] / biggest * 100) if biggest > 0 else 0.0
    totals = {k: sum((r[k] for r in rows), ZERO) for k in ("in", "out", "none")}

    def _out_sum(has_person: bool):
        cond = Transaction.person_id.is_not(None) if has_person else Transaction.person_id.is_(None)
        return _dec(db.scalar(
            select(func.sum(Transaction.amount)).where(
                Transaction.date >= first, Transaction.date < nxt,
                Transaction.deleted_at.is_(None), Transaction.direction == "out", cond)))

    totals["out_mine"] = _out_sum(False)      # paid, no person: for me
    totals["out_others"] = _out_sum(True)     # paid, with a person: for them
    return {"rows": rows, "totals": totals, "first": first}


def export_rows(db: Session) -> list[dict]:
    stmt = (
        _joined_select()
        .where(Transaction.deleted_at.is_(None))
        .order_by(Transaction.date, Transaction.id)
    )
    return [_txn_dict(t, p, a) for t, p, a in db.execute(stmt)]


def top_people(db: Session, limit: int = 8) -> list[str]:
    """Most-used people first, for the quick-pick chips."""
    stmt = (
        select(Person.name)
        .join(Transaction, Transaction.person_id == Person.id)
        .where(Transaction.deleted_at.is_(None))
        .group_by(Person.name)
        .order_by(func.count(Transaction.id).desc(), Person.name)
        .limit(limit)
    )
    return list(db.scalars(stmt))


def day_counts(db: Session, start: dt.date, end: dt.date) -> dict:
    """How many live entries each day has (for the dots on the week strip)."""
    stmt = (
        select(Transaction.date, func.count(Transaction.id))
        .where(Transaction.date >= start, Transaction.date <= end,
               Transaction.deleted_at.is_(None))
        .group_by(Transaction.date)
    )
    counts = {day: n for day, n in db.execute(stmt)}
    for (day,) in db.execute(
        select(DayNote.date).where(DayNote.date >= start, DayNote.date <= end)
    ):
        counts[day] = counts.get(day, 0) + 1
    return counts


# ---------- day notes (what happened, not money) ----------

MAX_NOTE = 5000


def get_day_note(db: Session, on_date: dt.date) -> str:
    return db.scalar(select(DayNote.text).where(DayNote.date == on_date)) or ""


def set_day_note(db: Session, on_date: dt.date, text: str) -> None:
    text = (text or "").strip()
    if len(text) > MAX_NOTE:
        raise ValueError(f"Note is too long (max {MAX_NOTE} characters)")
    row = db.scalar(select(DayNote).where(DayNote.date == on_date))
    if not text:
        if row is not None:
            db.delete(row)
        return
    if row is None:
        db.add(DayNote(date=on_date, text=text))
    else:
        row.text = text


def list_journal(db: Session, q: str = "", page: int = 1, per_page: int = 30):
    stmt = select(DayNote).order_by(DayNote.date.desc())
    if q.strip():
        stmt = stmt.where(DayNote.text.icontains(q.strip(), autoescape=True))
    page = max(page, 1)
    rows = list(db.scalars(stmt.offset((page - 1) * per_page).limit(per_page + 1)))
    return rows[:per_page], len(rows) > per_page


# ---------- one person's page ----------

def get_person(db: Session, person_id: int) -> Person | None:
    return db.get(Person, person_id)


def person_summary(db: Session, person) -> dict | None:
    for entry in people_ledger(db):
        if entry["id"] == person.id:
            return entry
    return {"id": person.id, "name": person.name, "in": ZERO, "out": ZERO, "none": ZERO,
            "count": 0, "net": ZERO, "hue": sum(ord(ch) for ch in person.name) * 37 % 360,
            "initial": person.name[:1].upper()}


def list_person_entries(db: Session, person_id: int, page: int = 1, per_page: int = 40):
    page = max(page, 1)
    stmt = (
        _joined_select()
        .where(Transaction.person_id == person_id, Transaction.deleted_at.is_(None))
        .order_by(Transaction.date.desc(), Transaction.id.desc())
        .offset((page - 1) * per_page).limit(per_page + 1)
    )
    rows = [_txn_dict(t, p, a) for t, p, a in db.execute(stmt)]
    return rows[:per_page], len(rows) > per_page


# ---------- entries I still need to check ----------

def _unlisted_filter():
    return (Transaction.deleted_at.is_(None), Transaction.note.ilike("unlisted%"))


def list_unlisted(db: Session) -> list[dict]:
    stmt = _joined_select().where(*_unlisted_filter()).order_by(Transaction.date.desc(), Transaction.id.desc())
    return [_txn_dict(t, p, a) for t, p, a in db.execute(stmt)]


def count_unlisted(db: Session) -> int:
    return int(db.scalar(select(func.count(Transaction.id)).where(*_unlisted_filter())) or 0)
