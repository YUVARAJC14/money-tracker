import datetime as dt

import crud
from database import SessionLocal

with SessionLocal() as db:
    crud.add_transaction(
        db,
        date=dt.date(2026, 1, 2),
        amount="300",
        direction="in",
        account_name="GPay/Bank",
        person_name="Sudharsan",
        category="friends",
        note="drinks money",
    )
    db.commit()

    for t in crud.list_transactions(db, dt.date(2026, 1, 2)):
        print(t.id, t.date, t.direction, t.amount, t.note)