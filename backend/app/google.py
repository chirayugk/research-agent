"""Google sign-in (OAuth 2.0 authorization code flow with PKCE, OpenID Connect).

The web app (BFF) owns the browser redirects and the PKCE verifier; this module builds
the consent URL, exchanges the code for tokens with the client secret, and verifies the
ID token's signature against Google's published keys before trusting any claim.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from app.config import get_settings

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")


class GoogleAuthError(Exception):
    """Message is safe to show to the user."""


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str
    email: str
    name: str | None


def redirect_uri() -> str:
    return f"{get_settings().public_app_url}/api/auth/google/callback"


def authorization_url(state: str, code_challenge: str) -> str:
    s = get_settings()
    return f"{AUTH_URL}?" + urlencode(
        {
            "client_id": s.google_client_id,
            "redirect_uri": redirect_uri(),
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
    )


@lru_cache
def _jwks() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(CERTS_URL, cache_keys=True, lifespan=3600)


def verify_id_token(id_token: str) -> dict[str, Any]:
    try:
        key = _jwks().get_signing_key_from_jwt(id_token)
        return jwt.decode(
            id_token,
            key.key,
            algorithms=["RS256"],
            audience=get_settings().google_client_id,
            issuer=ISSUERS,
            options={"require": ["exp", "iat", "sub", "aud", "iss"]},
        )
    except jwt.PyJWTError as e:
        raise GoogleAuthError("Google sign-in could not be verified.") from e


def exchange_code(code: str, code_verifier: str) -> dict[str, Any]:
    """Code -> verified ID token claims."""
    s = get_settings()
    try:
        r = httpx.post(
            TOKEN_URL,
            data={
                "code": code,
                "code_verifier": code_verifier,
                "client_id": s.google_client_id,
                "client_secret": s.google_client_secret.get_secret_value(),
                "redirect_uri": redirect_uri(),
                "grant_type": "authorization_code",
            },
            timeout=10,
        )
    except httpx.HTTPError as e:
        raise GoogleAuthError("Could not reach Google. Please try again.") from e
    if r.status_code != 200 or "id_token" not in r.json():
        raise GoogleAuthError("Google sign-in failed or expired. Please try again.")
    return verify_id_token(r.json()["id_token"])


def identity_from_claims(claims: dict[str, Any]) -> GoogleIdentity:
    """Enforce our account rules on verified claims."""
    email = str(claims.get("email") or "").lower()
    if not email or claims.get("email_verified") is not True:
        raise GoogleAuthError("Your Google account needs a verified email address.")
    allowed = {
        d.strip().lower() for d in get_settings().google_allowed_domains.split(",") if d.strip()
    }
    if allowed and email.rsplit("@", 1)[-1] not in allowed:
        raise GoogleAuthError("Please sign in with a Gmail account (@gmail.com).")
    name = claims.get("name")
    return GoogleIdentity(
        sub=str(claims["sub"]), email=email, name=str(name)[:120] if name else None
    )
