"""API tests: authentication (password + Google), authorization, credits, Razorpay billing, SSE runs."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Iterator
from typing import Any

import jwt
import pytest
from fastapi.testclient import TestClient

from app import google, security
from app.config import get_settings
from app.routers import auth as auth_router
from app.routers import billing
from app.runs import manager
from app.security import hash_password
from db.models import User
from db.session import get_sessionmaker
from tests.test_graph import fake_world  # noqa: F401  (fixture re-export)

PW = "Correct-Horse-9"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("JWT_SECRET", "test-secret-" + "x" * 40)
    monkeypatch.setenv("ALLOW_REGISTRATION", "true")  # password sign-up drives most tests
    security._secret.cache_clear()
    manager._sem = None  # bound to the previous test's event loop
    manager._buses.clear()
    auth_router._pair_limiter._hits.clear()
    auth_router._email_limiter._hits.clear()
    from app.main import app

    with TestClient(app) as c:
        yield c
    security._secret.cache_clear()


def register(c: TestClient, email: str, pw: str = PW) -> dict[str, Any]:
    r = c.post("/api/auth/register", json={"email": email, "password": pw})
    assert r.status_code == 201, r.text
    return r.json()


def login(c: TestClient, email: str, pw: str = PW) -> dict[str, Any]:
    r = c.post("/api/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return r.json()


def auth(tokens: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def make_admin(email: str = "admin@example.com") -> None:
    with get_sessionmaker()() as s:
        s.add(User(email=email, role="admin", password_hash=hash_password(PW)))
        s.commit()


# ---------------------------------------------------------------- authentication


def test_register_login_me(client: TestClient) -> None:
    u = register(client, "Alice@Example.com")
    assert u["email"] == "alice@example.com" and u["role"] == "user"
    assert "password_hash" not in u
    t = login(client, "alice@example.com")
    me = client.get("/api/auth/me", headers=auth(t)).json()
    assert me["email"] == "alice@example.com"


@pytest.mark.parametrize("pw", ["short1A", "alllowercase123", "NoDigitsHereAtAll"])
def test_weak_passwords_rejected(client: TestClient, pw: str) -> None:
    r = client.post("/api/auth/register", json={"email": "a@example.com", "password": pw})
    assert r.status_code == 422


def test_duplicate_registration(client: TestClient) -> None:
    register(client, "a@example.com")
    r = client.post("/api/auth/register", json={"email": "A@example.com", "password": PW})
    assert r.status_code == 409


def test_login_failures_are_rate_limited(client: TestClient) -> None:
    register(client, "a@example.com")
    for _ in range(5):
        r = client.post(
            "/api/auth/login", json={"email": "a@example.com", "password": "Wrong-pass-1"}
        )
        assert r.status_code == 401
        assert r.json()["detail"] == "Invalid email or password"
    r = client.post("/api/auth/login", json={"email": "a@example.com", "password": PW})
    assert r.status_code == 429 and "Retry-After" in r.headers


def test_unknown_email_same_error_as_bad_password(client: TestClient) -> None:
    r = client.post("/api/auth/login", json={"email": "ghost@example.com", "password": PW})
    assert r.status_code == 401 and r.json()["detail"] == "Invalid email or password"


def test_refresh_rotation_and_reuse_detection(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    register(client, "a@example.com")
    t1 = login(client, "a@example.com")
    r = client.post("/api/auth/refresh", json={"refresh_token": t1["refresh_token"]})
    assert r.status_code == 200
    t2 = r.json()
    assert t2["refresh_token"] != t1["refresh_token"]
    # Outside the grace window, replaying the rotated token = theft signal:
    # rejected AND the whole family (incl. the new token) is revoked.
    monkeypatch.setattr(security, "REUSE_GRACE_S", -1)
    assert (
        client.post("/api/auth/refresh", json={"refresh_token": t1["refresh_token"]}).status_code
        == 401
    )
    assert (
        client.post("/api/auth/refresh", json={"refresh_token": t2["refresh_token"]}).status_code
        == 401
    )


def test_concurrent_refresh_within_grace_is_tolerated(client: TestClient) -> None:
    """Two browser requests refreshing with the same token at once must not log the user out."""
    register(client, "a@example.com")
    t1 = login(client, "a@example.com")
    a = client.post("/api/auth/refresh", json={"refresh_token": t1["refresh_token"]})
    b = client.post("/api/auth/refresh", json={"refresh_token": t1["refresh_token"]})
    assert a.status_code == 200 and b.status_code == 200
    for t in (a.json(), b.json()):
        assert (
            client.post("/api/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code
            == 200
        )


def test_reuse_after_logout_is_rejected_even_in_grace(client: TestClient) -> None:
    register(client, "a@example.com")
    t1 = login(client, "a@example.com")
    t2 = client.post("/api/auth/refresh", json={"refresh_token": t1["refresh_token"]}).json()
    client.post("/api/auth/logout", json={"refresh_token": t2["refresh_token"]})
    assert (
        client.post("/api/auth/refresh", json={"refresh_token": t1["refresh_token"]}).status_code
        == 401
    )


def test_logout_revokes_refresh_token(client: TestClient) -> None:
    register(client, "a@example.com")
    t = login(client, "a@example.com")
    assert (
        client.post("/api/auth/logout", json={"refresh_token": t["refresh_token"]}).status_code
        == 204
    )
    assert (
        client.post("/api/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code
        == 401
    )


def test_bad_tokens_rejected(client: TestClient) -> None:
    assert client.get("/api/auth/me").status_code == 401
    assert (
        client.get("/api/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401
    )
    u = register(client, "a@example.com")
    forged = jwt.encode({"sub": u["id"], "type": "access"}, key="", algorithm="none")
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401
    )
    other_key = jwt.encode(
        {
            "sub": u["id"],
            "type": "access",
            "iss": "research-agent",
            "iat": int(time.time()),
            "exp": int(time.time()) + 600,
        },
        "some-other-secret-that-is-long-enough-123",
        algorithm="HS256",
    )
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {other_key}"}).status_code
        == 401
    )


# ---------------------------------------------------------------- authorization


def test_users_cannot_access_admin_endpoints(client: TestClient) -> None:
    register(client, "a@example.com")
    t = login(client, "a@example.com")
    for path in ("/api/admin/users", "/api/admin/runs", "/api/admin/stats"):
        assert client.get(path, headers=auth(t)).status_code == 403


def test_role_in_token_is_not_trusted(client: TestClient) -> None:
    """A user whose role was demoted keeps a token saying 'admin': the DB wins."""
    make_admin()
    t = login(client, "admin@example.com")
    with get_sessionmaker()() as s:
        u = s.query(User).filter_by(email="admin@example.com").one()
        u.role = "user"
        s.commit()
    assert client.get("/api/admin/users", headers=auth(t)).status_code == 403


def test_disable_user_blocks_access_and_refresh(client: TestClient) -> None:
    make_admin()
    admin = login(client, "admin@example.com")
    u = register(client, "bob@example.com")
    bob = login(client, "bob@example.com")
    r = client.patch(f"/api/admin/users/{u['id']}", json={"is_active": False}, headers=auth(admin))
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert client.get("/api/auth/me", headers=auth(bob)).status_code == 401
    assert (
        client.post("/api/auth/refresh", json={"refresh_token": bob["refresh_token"]}).status_code
        == 401
    )
    assert (
        client.post(
            "/api/auth/login", json={"email": "bob@example.com", "password": PW}
        ).status_code
        == 403
    )


def test_admin_cannot_demote_self(client: TestClient) -> None:
    make_admin()
    admin = login(client, "admin@example.com")
    me = client.get("/api/auth/me", headers=auth(admin)).json()
    r = client.patch(f"/api/admin/users/{me['id']}", json={"role": "user"}, headers=auth(admin))
    assert r.status_code == 400


# ---------------------------------------------------------------- runs


def wait_for_run(c: TestClient, run_id: str, headers: dict[str, str]) -> list[dict[str, Any]]:
    """Consume the SSE stream until the terminal status event."""
    events = []
    with c.stream("GET", f"/api/runs/{run_id}/events", headers=headers) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        for line in r.iter_lines():
            if line.startswith("data:"):
                ev = json.loads(line[5:].strip())
                events.append(ev)
                if ev["type"] == "status" and ev["status"] in (
                    "succeeded",
                    "failed",
                    "needs_input",
                ):
                    break
    return events


@pytest.mark.usefixtures("fake_world")
def test_run_lifecycle_with_live_events(client: TestClient) -> None:
    register(client, "a@example.com")
    t = login(client, "a@example.com")
    r = client.post("/api/runs", json={"query": "  TST "}, headers=auth(t))
    assert r.status_code == 202
    run = r.json()
    assert run["status"] == "queued" and run["query"] == "TST"

    events = wait_for_run(client, run["id"], auth(t))
    types = [e["type"] for e in events]
    assert "node_start" in types and "token" in types
    assert events[-1] == {"type": "status", "status": "succeeded", "error": None}

    detail = client.get(f"/api/runs/{run['id']}", headers=auth(t)).json()
    assert detail["status"] == "succeeded" and detail["ticker"] == "TST"
    assert detail["brief_md"].startswith("# Test Co (TST)")
    assert detail["result"]["sources"][0]["id"] == "S1"

    listed = client.get("/api/runs", headers=auth(t)).json()
    assert [x["id"] for x in listed] == [run["id"]]

    # replay after completion still works (late subscriber)
    assert wait_for_run(client, run["id"], auth(t))[-1]["status"] == "succeeded"


@pytest.mark.usefixtures("fake_world")
def test_runs_are_private_to_owner_but_visible_to_admin(client: TestClient) -> None:
    make_admin()
    register(client, "a@example.com")
    register(client, "b@example.com")
    a, b, admin = (
        login(client, e) for e in ("a@example.com", "b@example.com", "admin@example.com")
    )
    run = client.post("/api/runs", json={"query": "TST"}, headers=auth(a)).json()
    wait_for_run(client, run["id"], auth(a))

    assert client.get(f"/api/runs/{run['id']}", headers=auth(b)).status_code == 404
    assert client.get(f"/api/runs/{run['id']}/events", headers=auth(b)).status_code == 404
    assert client.delete(f"/api/runs/{run['id']}", headers=auth(b)).status_code == 404
    assert client.get("/api/runs", headers=auth(b)).json() == []
    assert client.get(f"/api/runs/{run['id']}", headers=auth(admin)).status_code == 200
    rows = client.get("/api/admin/runs", headers=auth(admin)).json()
    assert rows[0]["user_email"] == "a@example.com"
    users = {u["email"]: u for u in client.get("/api/admin/users", headers=auth(admin)).json()}
    assert users["a@example.com"]["runs_total"] == 1

    assert client.delete(f"/api/runs/{run['id']}", headers=auth(a)).status_code == 204
    assert client.get(f"/api/runs/{run['id']}", headers=auth(a)).status_code == 404


@pytest.mark.usefixtures("fake_world")
def test_one_free_brief_per_lifetime_then_payment_required(client: TestClient) -> None:
    make_admin()
    admin = login(client, "admin@example.com")
    register(client, "a@example.com")
    a = login(client, "a@example.com")
    usage = client.get("/api/auth/me/usage", headers=auth(a)).json()
    assert usage["credits"] == 1 and usage["free_runs"] == 1 and usage["runs_total"] == 0
    assert usage["plan"] == {
        "name": "Basic",
        "price_minor": 85000,
        "currency": "inr",
        "credits": 10,
    }

    first = client.post("/api/runs", json={"query": "TST"}, headers=auth(a))
    assert first.status_code == 202
    wait_for_run(client, first.json()["id"], auth(a))
    second = client.post("/api/runs", json={"query": "TST"}, headers=auth(a))
    assert second.status_code == 402 and "free brief" in second.json()["detail"]
    usage = client.get("/api/auth/me/usage", headers=auth(a)).json()
    assert usage["credits"] == 0 and usage["runs_total"] == 1

    # admins are unlimited and are never charged
    assert client.get("/api/auth/me/usage", headers=auth(admin)).json()["credits"] is None
    for _ in range(2):
        r = client.post("/api/runs", json={"query": "TST"}, headers=auth(admin))
        assert r.status_code == 202
        wait_for_run(client, r.json()["id"], auth(admin))


@pytest.mark.usefixtures("fake_world")
def test_failed_run_refunds_the_credit(client: TestClient) -> None:
    register(client, "a@example.com")
    t = login(client, "a@example.com")
    run = client.post("/api/runs", json={"query": "zzz nothing"}, headers=auth(t)).json()
    assert wait_for_run(client, run["id"], auth(t))[-1]["status"] == "failed"
    assert client.get("/api/auth/me/usage", headers=auth(t)).json()["credits"] == 1


def test_admin_can_grant_credits(client: TestClient) -> None:
    make_admin()
    admin = login(client, "admin@example.com")
    u = register(client, "a@example.com")
    r = client.patch(f"/api/admin/users/{u['id']}", json={"add_credits": 5}, headers=auth(admin))
    assert r.status_code == 200 and r.json()["credits"] == 6
    r = client.patch(f"/api/admin/users/{u['id']}", json={"add_credits": -50}, headers=auth(admin))
    assert r.json()["credits"] == 0


def test_password_registration_disabled_by_default(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import Settings

    assert Settings.model_fields["allow_registration"].default is False
    monkeypatch.setenv("ALLOW_REGISTRATION", "false")
    get_settings.cache_clear()
    r = client.post("/api/auth/register", json={"email": "a@example.com", "password": PW})
    assert r.status_code == 403


# ---------------------------------------------------------------- Google sign-in


@pytest.fixture
def google_on(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Configure Google and replace the network exchange with fixed (verified) claims."""
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "shh")
    get_settings.cache_clear()
    claims: dict[str, Any] = {
        "sub": "g-123",
        "email": "Person@gmail.com",
        "email_verified": True,
        "name": "Pat Person",
    }
    monkeypatch.setattr(google, "exchange_code", lambda code, verifier: claims)
    return claims


GOOGLE_BODY = {"code": "4/abcdefghijk", "code_verifier": "v" * 43}


def test_google_not_configured(client: TestClient) -> None:
    assert client.post("/api/auth/google", json=GOOGLE_BODY).status_code == 503
    r = client.get("/api/auth/google/url", params={"state": "s" * 20, "code_challenge": "c" * 43})
    assert r.status_code == 503


def test_google_url_has_pkce_and_redirect(client: TestClient, google_on: dict[str, Any]) -> None:
    r = client.get("/api/auth/google/url", params={"state": "s" * 20, "code_challenge": "c" * 43})
    url = r.json()["url"]
    assert url.startswith("https://accounts.google.com/")
    assert "code_challenge_method=S256" in url and "state=" + "s" * 20 in url
    assert "redirect_uri=http%3A%2F%2Flocalhost%3A3000%2Fapi%2Fauth%2Fgoogle%2Fcallback" in url


def test_google_signup_once_then_signin(client: TestClient, google_on: dict[str, Any]) -> None:
    t = client.post("/api/auth/google", json=GOOGLE_BODY).json()
    assert t["user"]["email"] == "person@gmail.com" and t["user"]["credits"] == 1
    assert t["user"]["name"] == "Pat Person"
    with get_sessionmaker()() as s:
        s.query(User).filter_by(email="person@gmail.com").one().credits = 0  # used it
        s.commit()
    # Signing in again (same Google account) must not grant another free brief.
    again = client.post("/api/auth/google", json=GOOGLE_BODY).json()
    assert again["user"]["id"] == t["user"]["id"] and again["user"]["credits"] == 0
    with get_sessionmaker()() as s:
        assert s.query(User).count() == 1


def test_google_requires_verified_gmail(client: TestClient, google_on: dict[str, Any]) -> None:
    google_on["email_verified"] = False
    assert client.post("/api/auth/google", json=GOOGLE_BODY).status_code == 401
    google_on.update(email_verified=True, email="someone@company.com")
    r = client.post("/api/auth/google", json=GOOGLE_BODY)
    assert r.status_code == 401 and "Gmail" in r.json()["detail"]


def test_google_links_existing_password_account(
    client: TestClient, google_on: dict[str, Any]
) -> None:
    u = register(client, "person@gmail.com")
    t = client.post("/api/auth/google", json=GOOGLE_BODY).json()
    assert t["user"]["id"] == u["id"] and t["user"]["credits"] == 1  # no second grant
    google_on["sub"] = "g-other"  # a different Google account claiming the same email
    assert client.post("/api/auth/google", json=GOOGLE_BODY).status_code == 409


# ---------------------------------------------------------------- billing


@pytest.fixture
def razorpay_on(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_x")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "secret")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "whsec_test")
    get_settings.cache_clear()
    return "whsec_test"


def paid_link(user_id: str, link_id: str = "plink_Test123") -> dict[str, Any]:
    return {
        "id": link_id,
        "status": "paid",
        "notes": {"user_id": user_id, "credits": "10"},
        "amount": 85000,
        "amount_paid": 85000,
        "currency": "INR",
    }


def signed(payload: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()


def test_billing_not_configured(client: TestClient) -> None:
    register(client, "a@example.com")
    t = login(client, "a@example.com")
    assert client.post("/api/billing/checkout", headers=auth(t)).status_code == 503
    assert client.get("/api/auth/me/usage", headers=auth(t)).json()["billing_enabled"] is False


def test_checkout_creates_payment_link(
    client: TestClient, razorpay_on: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    u = register(client, "a@example.com")
    t = login(client, "a@example.com")
    seen: dict[str, Any] = {}

    def fake_request(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        seen.update(method=method, path=path, body=body)
        return {"id": "plink_Test123", "short_url": "https://rzp.io/i/abc"}

    monkeypatch.setattr(billing, "razorpay_request", fake_request)
    r = client.post("/api/billing/checkout", headers=auth(t))
    assert r.json() == {"url": "https://rzp.io/i/abc"}
    assert seen["method"] == "POST" and seen["path"] == "/payment_links"
    body = seen["body"]
    assert body["amount"] == 85000 and body["currency"] == "INR"
    assert body["notes"] == {"user_id": u["id"], "credits": "10"}
    assert body["callback_url"] == "http://localhost:3000/dashboard?checkout=success"
    assert body["options"] == {"checkout": {"method": {"upi": False}}}  # test key: no UPI QR

    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_live_x")
    get_settings.cache_clear()
    client.post("/api/billing/checkout", headers=auth(t))
    assert "options" not in seen["body"]  # live key: UPI stays on


def test_webhook_grants_credits_once(client: TestClient, razorpay_on: str) -> None:
    u = register(client, "a@example.com")
    t = login(client, "a@example.com")
    payload = json.dumps(
        {"event": "payment_link.paid", "payload": {"payment_link": {"entity": paid_link(u["id"])}}}
    ).encode()
    bad = client.post(
        "/api/billing/webhook", content=payload, headers={"x-razorpay-signature": "nope"}
    )
    assert bad.status_code == 400
    for _ in range(2):  # Razorpay retries deliveries: must be idempotent
        r = client.post(
            "/api/billing/webhook",
            content=payload,
            headers={"x-razorpay-signature": signed(payload, razorpay_on)},
        )
        assert r.status_code == 200
    assert client.get("/api/auth/me/usage", headers=auth(t)).json()["credits"] == 11


def test_confirm_checks_owner_and_is_idempotent(
    client: TestClient, razorpay_on: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = register(client, "a@example.com")
    register(client, "b@example.com")
    ta, tb = login(client, "a@example.com"), login(client, "b@example.com")
    monkeypatch.setattr(
        billing, "razorpay_request", lambda method, path, body=None: paid_link(a["id"])
    )
    body = {"payment_link_id": "plink_Test123"}
    assert client.post("/api/billing/confirm", json=body, headers=auth(tb)).status_code == 404
    r = client.post("/api/billing/confirm", json=body, headers=auth(ta))
    assert r.json() == {"credits": 11, "added": 10}
    r = client.post("/api/billing/confirm", json=body, headers=auth(ta))
    assert r.json() == {"credits": 11, "added": 0}


def test_confirm_rejects_unpaid_link(
    client: TestClient, razorpay_on: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = register(client, "a@example.com")
    ta = login(client, "a@example.com")
    monkeypatch.setattr(
        billing,
        "razorpay_request",
        lambda method, path, body=None: {**paid_link(a["id"]), "status": "created"},
    )
    r = client.post("/api/billing/confirm", json={"payment_link_id": "plink_X1"}, headers=auth(ta))
    assert r.status_code == 409
    assert client.get("/api/auth/me/usage", headers=auth(ta)).json()["credits"] == 1


@pytest.mark.usefixtures("fake_world")
def test_unresolvable_query_needs_input_or_fails(client: TestClient) -> None:
    register(client, "a@example.com")
    t = login(client, "a@example.com")
    run = client.post("/api/runs", json={"query": "zzz nothing"}, headers=auth(t)).json()
    assert wait_for_run(client, run["id"], auth(t))[-1]["status"] == "failed"
    detail = client.get(f"/api/runs/{run['id']}", headers=auth(t)).json()
    assert "Could not find" in detail["error"]


# ---------------------------------------------------------------- deployment


def test_internal_key_locks_the_api(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INTERNAL_API_KEY", "k" * 40)
    get_settings.cache_clear()
    assert client.get("/health").status_code == 200  # host health checks stay open
    assert (
        client.post("/api/auth/login", json={"email": "a@example.com", "password": PW}).status_code
        == 404
    )
    r = client.post(
        "/api/auth/login",
        json={"email": "ghost@example.com", "password": PW},
        headers={"x-internal-key": "k" * 40},
    )
    assert r.status_code == 401  # reached the real endpoint


@pytest.mark.parametrize(
    "url",
    ["postgres://u:p@h/db?sslmode=require", "postgresql://u:p@h/db?sslmode=require"],
)
def test_hosted_database_urls_get_the_psycopg_driver(url: str) -> None:
    from app.config import Settings

    assert (
        Settings(database_url=url).database_url == "postgresql+psycopg://u:p@h/db?sslmode=require"
    )
