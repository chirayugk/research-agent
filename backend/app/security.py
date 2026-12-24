"""Password hashing (argon2), access JWTs, and rotating refresh tokens."""

from __future__ import annotations

import hashlib
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from db.models import RefreshToken, User

log = logging.getLogger(__name__)
_hasher = PasswordHasher()  # argon2id with library-recommended parameters
# Verified against when the email doesn't exist, so response time doesn't reveal accounts.
_DUMMY_HASH = _hasher.hash("timing-equaliser")
ALGORITHM = "HS256"
# Concurrent requests may refresh with the same token; tolerate that briefly (cf. Auth0
# "reuse interval") instead of treating it as theft.
REUSE_GRACE_S = 30


class AuthError(Exception):
    pass


# --------------------------------------------------------------------------- passwords


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


# --------------------------------------------------------------------------- JWT


@lru_cache
def _secret() -> str:
    s = get_settings()
    if s.jwt_secret:
        if s.is_prod and len(s.jwt_secret) < 32:
            raise RuntimeError("JWT_SECRET must be at least 32 characters in production")
        return s.jwt_secret
    if s.is_prod:
        raise RuntimeError("JWT_SECRET is required when ENVIRONMENT=prod")
    log.warning("JWT_SECRET not set: using a random per-process secret (dev only)")
    return secrets.token_urlsafe(48)


def create_access_token(user: User) -> tuple[str, int]:
    s = get_settings()
    now = datetime.now(UTC)
    ttl = s.access_token_minutes * 60
    claims = {
        "sub": user.id,
        "role": user.role,  # informational for the UI; authorization re-reads the DB
        "type": "access",
        "iss": s.jwt_issuer,
        "iat": now,
        "exp": now + timedelta(seconds=ttl),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(claims, _secret(), algorithm=ALGORITHM), ttl


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        claims = jwt.decode(
            token,
            _secret(),
            algorithms=[ALGORITHM],  # pinned: never accept alg=none or RS/HS confusion
            issuer=get_settings().jwt_issuer,
            options={"require": ["exp", "iat", "sub", "type"]},
        )
    except jwt.PyJWTError as e:
        raise AuthError(f"invalid token: {e}") from e
    if claims.get("type") != "access":
        raise AuthError("wrong token type")
    return claims


# --------------------------------------------------------------------------- refresh tokens


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_refresh_token(
    db: Session,
    user: User,
    *,
    family_id: str | None = None,
    user_agent: str | None = None,
    ip: str | None = None,
) -> str:
    token = secrets.token_urlsafe(48)
    db.add(
        RefreshToken(
            user_id=user.id,
            family_id=family_id or str(uuid.uuid4()),
            token_hash=_hash_token(token),
            expires_at=datetime.now(UTC) + timedelta(days=get_settings().refresh_token_days),
            user_agent=(user_agent or "")[:255] or None,
            ip=ip,
        )
    )
    return token


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)  # SQLite drops tzinfo


def revoke_family(db: Session, family_id: str, reason: str = "logout") -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC), revoked_reason=reason)
    )


def revoke_all_for_user(db: Session, user_id: str, reason: str = "disabled") -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC), revoked_reason=reason)
    )


def rotate_refresh_token(
    db: Session, token: str, *, user_agent: str | None = None, ip: str | None = None
) -> tuple[User, str]:
    """Validate + rotate. Reuse of a revoked token revokes the whole family (theft signal)."""
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == _hash_token(token)))
    if row is None:
        raise AuthError("unknown refresh token")
    in_grace = False
    if row.revoked_at is not None:
        in_grace = (
            row.revoked_reason == "rotated"
            and (datetime.now(UTC) - _aware(row.revoked_at)).total_seconds() <= REUSE_GRACE_S
        )
        family_alive = db.scalar(
            select(RefreshToken.id).where(
                RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None)
            )
        )
        if not (in_grace and family_alive):
            log.warning("refresh token reuse detected; revoking family %s", row.family_id)
            revoke_family(db, row.family_id, reason="reuse")
            db.commit()
            raise AuthError("refresh token reuse detected")
    if _aware(row.expires_at) < datetime.now(UTC):
        raise AuthError("refresh token expired")
    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        revoke_family(db, row.family_id)
        db.commit()
        raise AuthError("account disabled")
    if not in_grace:
        row.revoked_at = datetime.now(UTC)
        row.revoked_reason = "rotated"
    new = issue_refresh_token(db, user, family_id=row.family_id, user_agent=user_agent, ip=ip)
    db.commit()
    return user, new


def revoke_refresh_token(db: Session, token: str) -> None:
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == _hash_token(token)))
    if row is not None:
        revoke_family(db, row.family_id)
        db.commit()
