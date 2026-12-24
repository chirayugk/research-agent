from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import case, func, select

from app.credits import add_credits
from app.deps import DB, AdminUser, start_of_utc_day
from app.schemas import AdminUserRow, RunSummary, UserAdminUpdate, UserOut
from app.security import revoke_all_for_user
from db.models import Run, User

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/users", response_model=list[AdminUserRow])
def list_users(_: AdminUser, db: DB) -> list[AdminUserRow]:
    today = start_of_utc_day()
    q = (
        select(
            User,
            func.count(Run.id),
            func.coalesce(func.sum(case((Run.created_at >= today, 1), else_=0)), 0),
            func.coalesce(func.sum(Run.cost_usd), 0.0),
        )
        .outerjoin(Run, Run.user_id == User.id)
        .group_by(User.id)
        .order_by(User.created_at)
    )
    return [
        AdminUserRow(
            **UserOut.model_validate(u).model_dump(),
            runs_total=int(total),
            runs_today=int(today_n),
            cost_usd_total=round(float(cost), 4),
        )
        for u, total, today_n, cost in db.execute(q).all()
    ]


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(user_id: str, body: UserAdminUpdate, admin: AdminUser, db: DB) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if user.id == admin.id and (body.role == "user" or body.is_active is False):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You can't demote or disable yourself")
    if body.role is not None:
        user.role = body.role
    if body.is_active is not None:
        user.is_active = body.is_active
        if not body.is_active:
            revoke_all_for_user(db, user.id)  # sign them out everywhere
    if body.add_credits:
        add_credits(db, user.id, body.add_credits)
    db.commit()
    db.refresh(user)
    return user


@router.get("/runs", response_model=list[RunSummary])
def list_all_runs(
    _: AdminUser,
    db: DB,
    user_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[RunSummary]:
    q = select(Run, User.email).join(User).order_by(Run.created_at.desc()).limit(limit)
    if user_id:
        q = q.where(Run.user_id == user_id)
    return [
        RunSummary.model_validate(r).model_copy(update={"user_email": email})
        for r, email in db.execute(q).all()
    ]


@router.get("/stats")
def stats(_: AdminUser, db: DB) -> dict[str, Any]:
    today = start_of_utc_day()
    users = db.scalar(select(func.count(User.id))) or 0
    total, cost = db.execute(
        select(func.count(Run.id), func.coalesce(func.sum(Run.cost_usd), 0.0))
    ).one()
    t_total, t_cost = db.execute(
        select(func.count(Run.id), func.coalesce(func.sum(Run.cost_usd), 0.0)).where(
            Run.created_at >= today
        )
    ).one()
    by_status = dict(db.execute(select(Run.status, func.count(Run.id)).group_by(Run.status)).all())
    return {
        "users": users,
        "runs_total": total,
        "cost_usd_total": round(float(cost), 4),
        "runs_today": t_total,
        "cost_usd_today": round(float(t_cost), 4),
        "runs_by_status": by_status,
    }
