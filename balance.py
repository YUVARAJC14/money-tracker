"""The daily balance check: computed balance vs the balance you actually saw."""
import datetime as dt
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy import func

from models import Account, DayBalance, Transaction

ZERO = Decimal("0.00")


def _sum(db: Session, account_id: int, direction: str, after, upto) -> Decimal:
    stmt = select(func.coalesce(func.sum(Transaction.amount), 0)).where(
        Transaction.account_id == account_id,
        Transaction.direction == direction,
        Transaction.deleted_at.is_(None),
        Transaction.date <= upto,
    )
    if after is not None:
        stmt = stmt.where(Transaction.date > after)
    return Decimal(str(db.scalar(stmt)))


def computed_balance(opening: Decimal, total_in: Decimal, total_out: Decimal) -> Decimal:
    return opening + total_in - total_out


def day_check(db: Session, account: Account, on_date: dt.date) -> dict:
    """Start from the last saved actual balance before this day, add every IN and
    subtract every OUT since then, and compare with the actual balance of this day."""
    last = db.scalar(
        select(DayBalance)
        .where(DayBalance.account_id == account.id, DayBalance.date < on_date)
        .order_by(DayBalance.date.desc())
        .limit(1)
    )
    opening = Decimal(str(last.actual_balance)) if last else ZERO
    after = last.date if last else None

    total_in = _sum(db, account.id, "in", after, on_date)
    total_out = _sum(db, account.id, "out", after, on_date)
    computed = computed_balance(opening, total_in, total_out)

    today_row = db.scalar(
        select(DayBalance).where(
            DayBalance.account_id == account.id, DayBalance.date == on_date
        )
    )
    actual = Decimal(str(today_row.actual_balance)) if today_row else None
    diff = (actual - computed) if actual is not None else None

    return {
        "account": account,
        "opening": opening,
        "opening_date": after,
        "has_opening": last is not None,
        "is_start": actual is not None and last is None,
        "total_in": total_in,
        "total_out": total_out,
        "computed": computed,
        "actual": actual,
        "diff": diff,
        "relevant": last is not None or actual is not None,
    }


def all_checks(db: Session, account: Account) -> list[dict]:
    """Check every day that has a saved actual balance, in one pass (fast on Neon).
    Uses the same rule as day_check: previous saved actual + IN - OUT since then.
    The very first saved balance has no known opening, so it is marked is_first."""
    saved = list(db.scalars(
        select(DayBalance).where(DayBalance.account_id == account.id).order_by(DayBalance.date)
    ))
    moves = db.execute(
        select(Transaction.date, Transaction.direction, Transaction.amount)
        .where(Transaction.account_id == account.id,
               Transaction.deleted_at.is_(None),
               Transaction.direction.in_(("in", "out")))
        .order_by(Transaction.date)
    ).all()

    results, i, prev_actual = [], 0, ZERO
    for n, row in enumerate(saved):
        net = ZERO
        while i < len(moves) and moves[i][0] <= row.date:
            amount = Decimal(str(moves[i][2]))
            net += amount if moves[i][1] == "in" else -amount
            i += 1
        computed = prev_actual + net
        actual = Decimal(str(row.actual_balance))
        results.append({
            "date": row.date, "computed": computed, "actual": actual,
            "diff": actual - computed, "is_first": n == 0,
        })
        prev_actual = actual
    return results
