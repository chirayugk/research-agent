"""Authentication + authorization dependencies.

Authorization always uses the *database* user (role, is_active), never JWT claims alone,
so disabling a user or changing a role takes effect on their next request.
"""

from __future__ import annotations

from datetime import UTC, datetime, time
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.security import AuthError, decode_access_token
from db.models import Run, User
from db.session import get_db

_bearer = HTTPBearer(auto_error=False)
DB = Annotated[Session, Depends(get_db)]


def _unauthorized(detail: str = "Not authenticated") -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED, detail=detail, headers={"WWW-Authenticate": "Bearer"}
    )


def current_user(
    db: DB, creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> User:
    if creds is None or creds.scheme.lower() != "bearer":
        raise _unauthorized()
    try:
        claims = decode_access_token(creds.credentials)
    except AuthError as e:
        raise _unauthorized("Invalid or expired token") from e
    user = db.get(User, claims["sub"])
    if user is None or not user.is_active:
        raise _unauthorized("Account not found or disabled")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def require_admin(user: CurrentUser) -> User:
    if user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Admin role required")
    return user


AdminUser = Annotated[User, Depends(require_admin)]


def start_of_utc_day() -> datetime:
    return datetime.combine(datetime.now(UTC).date(), time.min, tzinfo=UTC)


def runs_total(db: Session, user_id: str) -> int:
    return int(db.scalar(select(func.count(Run.id)).where(Run.user_id == user_id)) or 0)
