from sqlalchemy import select

from database import SessionLocal
from models import Account

ACCOUNTS = ["GPay/Bank", "Cash", "Supermoney"]


def seed():
    with SessionLocal() as db:
        for name in ACCOUNTS:
            exists = db.scalar(select(Account).where(Account.name == name))
            if exists is None:
                db.add(Account(name=name))
        db.commit()
        print("Accounts:", [a.name for a in db.scalars(select(Account))])


if __name__ == "__main__":
    seed()