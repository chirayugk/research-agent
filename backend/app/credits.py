"""Credit accounting. All balance changes are single conditional UPDATEs, so concurrent
requests can't spend the same credit twice or refund a run twice."""

from __future__ import annotations

from sqlalchemy import case, update
from sqlalchemy.orm import Session

from db.models import Run, User


def try_spend(db: Session, user_id: str) -> bool:
    """Take one credit if the user has one. Caller commits."""
    res = db.execute(
        update(User).where(User.id == user_id, User.credits > 0).values(credits=User.credits - 1)
    )
    return bool(res.rowcount)  # type: ignore[attr-defined]


def refund_run(db: Session, run_id: str, user_id: str) -> bool:
    """Give back the credit taken for a run, at most once. Caller commits."""
    res = db.execute(
        update(Run).where(Run.id == run_id, Run.charged.is_(True)).values(charged=False)
    )
    if not res.rowcount:  # type: ignore[attr-defined]
        return False
    db.execute(update(User).where(User.id == user_id).values(credits=User.credits + 1))
    return True


def add_credits(db: Session, user_id: str, n: int) -> None:
    """Add (or with n<0, remove) credits; never below zero. Caller commits."""
    new = User.credits + n
    db.execute(update(User).where(User.id == user_id).values(credits=case((new < 0, 0), else_=new)))
