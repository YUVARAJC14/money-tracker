import datetime as dt
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Account, Person, Transaction


def get_or_create_person(db: Session, name: str) -> Person:
    person = db.scalar(select(Person).where(Person.name == name))
    if person is None:
        person = Person(name=name)
        db.add(person)
        db.flush()
    return person


def add_transaction(
    db: Session, *, date, amount, direction,
    account_name=None, person_name=None, category="other", note=None,
) -> Transaction:
    account = None
    if account_name:
        account = db.scalar(select(Account).where(Account.name == account_name))
    person = get_or_create_person(db, person_name) if person_name else None

    txn = Transaction(
        date=date,
        amount=Decimal(str(amount)),
        direction=direction,
        account_id=account.id if account else None,
        person_id=person.id if person else None,
        category=category,
        note=note,
    )
    db.add(txn)
    db.flush()
    return txn


def list_transactions(db: Session, on_date: dt.date):
    stmt = (
        select(Transaction)
        .where(Transaction.date == on_date, Transaction.deleted_at.is_(None))
        .order_by(Transaction.id)
    )
    return list(db.scalars(stmt))