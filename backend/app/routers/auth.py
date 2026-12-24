from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import google
from app.config import get_settings
from app.deps import DB, CurrentUser, runs_total
from app.ratelimit import FailureLimiter
from app.schemas import (
    GoogleLoginIn,
    LoginIn,
    PlanOut,
    RefreshIn,
    RegisterIn,
    TokenPair,
    UsageOut,
    UserOut,
)
from app.security import (
    AuthError,
    create_access_token,
    hash_password,
    issue_refresh_token,
    revoke_refresh_token,
    rotate_refresh_token,
    verify_password,
)
from db.models import User

router = APIRouter(prefix="/api/auth", tags=["auth"])

_s = get_settings()
# Two limits: per (email, ip) stops a single attacker; per email caps distributed guessing.
_pair_limiter = FailureLimiter(_s.login_max_failures, _s.login_window_minutes * 60)
_email_limiter = FailureLimiter(_s.login_max_failures * 4, _s.login_window_minutes * 60)


def client_ip(request: Request) -> str:
    # The Next.js BFF forwards the browser IP. The API should not be publicly reachable
    # except through it (see README); otherwise this header is spoofable.
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()[:64]
    return request.client.host if request.client else "unknown"


def _tokens(db: DB, user: User, request: Request, refresh: str | None = None) -> TokenPair:
    access, ttl = create_access_token(user)
    if refresh is None:
        refresh = issue_refresh_token(
            db, user, user_agent=request.headers.get("user-agent"), ip=client_ip(request)
        )
        db.commit()
    return TokenPair(
        access_token=access,
        refresh_token=refresh,
        expires_in=ttl,
        user=UserOut.model_validate(user),
    )


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(body: RegisterIn, db: DB) -> User:
    if not get_settings().allow_registration:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Registration is disabled")
    email = body.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")
    user = User(
        email=email,
        name=body.name,
        password_hash=hash_password(body.password),
        credits=get_settings().free_runs,
    )
    db.add(user)
    db.commit()
    return user


@router.post("/login", response_model=TokenPair)
def login(body: LoginIn, request: Request, db: DB) -> TokenPair:
    email = body.email.lower()
    pair_key, email_key = f"{email}|{client_ip(request)}", email
    wait = max(_pair_limiter.blocked(pair_key), _email_limiter.blocked(email_key))
    if wait:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many failed attempts. Try again later.",
            headers={"Retry-After": str(int(wait) + 1)},
        )
    user = db.scalar(select(User).where(User.email == email))
    if not verify_password(body.password, user.password_hash if user else None):
        _pair_limiter.fail(pair_key)
        _email_limiter.fail(email_key)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    assert user is not None
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account has been disabled")
    _pair_limiter.reset(pair_key)
    user.last_login_at = datetime.now(UTC)
    return _tokens(db, user, request)


@router.get("/google/url")
def google_url(
    state: str = Query(min_length=16, max_length=128),
    code_challenge: str = Query(min_length=43, max_length=128),
) -> dict[str, str]:
    if not get_settings().google_enabled:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Google sign-in is not configured")
    return {"url": google.authorization_url(state, code_challenge)}


@router.post("/google", response_model=TokenPair)
def google_login(body: GoogleLoginIn, request: Request, db: DB) -> TokenPair:
    """Sign in or sign up with Google. One Google account = one user = one free brief."""
    s = get_settings()
    if not s.google_enabled:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Google sign-in is not configured")
    try:
        ident = google.identity_from_claims(google.exchange_code(body.code, body.code_verifier))
    except google.GoogleAuthError as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(e)) from e

    user = db.scalar(select(User).where(User.google_sub == ident.sub))
    if user is None:
        # Google has verified this address, so it's safe to link an existing account to it.
        user = db.scalar(select(User).where(User.email == ident.email))
        if user is not None and user.google_sub is None:
            user.google_sub = ident.sub
        elif user is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "This email is linked to a different Google account"
            )
        else:
            user = User(
                email=ident.email, name=ident.name, google_sub=ident.sub, credits=s.free_runs
            )
            db.add(user)
            try:
                db.flush()
            except IntegrityError as e:  # two first-time sign-ins racing
                db.rollback()
                raise HTTPException(status.HTTP_409_CONFLICT, "Please try signing in again") from e
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account has been disabled")
    if not user.name and ident.name:
        user.name = ident.name
    user.last_login_at = datetime.now(UTC)
    return _tokens(db, user, request)


@router.post("/refresh", response_model=TokenPair)
def refresh(body: RefreshIn, request: Request, db: DB) -> TokenPair:
    try:
        user, new_refresh = rotate_refresh_token(
            db,
            body.refresh_token,
            user_agent=request.headers.get("user-agent"),
            ip=client_ip(request),
        )
    except AuthError as e:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Session expired. Please sign in again."
        ) from e
    return _tokens(db, user, request, refresh=new_refresh)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(body: RefreshIn, db: DB) -> None:
    revoke_refresh_token(db, body.refresh_token)


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> User:
    return user


@router.get("/me/usage", response_model=UsageOut)
def usage(user: CurrentUser, db: DB) -> UsageOut:
    s = get_settings()
    return UsageOut(
        credits=None if user.role == "admin" else user.credits,
        runs_total=runs_total(db, user.id),
        free_runs=s.free_runs,
        billing_enabled=s.billing_enabled,
        plan=PlanOut(
            name=s.plan_name,
            price_minor=s.plan_price_minor,
            currency=s.plan_currency,
            credits=s.plan_credits,
        ),
    )
