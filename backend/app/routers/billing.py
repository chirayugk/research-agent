"""Razorpay Payment Links for credit packs (works in Razorpay test mode, no KYC needed).

Flow: we create a Payment Link for the signed-in user and send them to Razorpay's hosted
page (UPI, cards, netbanking). Credits are granted when Razorpay says the link is paid:
by the signed `payment_link.paid` webhook (source of truth in production), or by /confirm
when the user lands back on the app, which re-fetches the link from Razorpay's API, so
local dev works without a public webhook URL. A unique Payment row per link makes both
idempotent.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.credits import add_credits
from app.deps import DB, CurrentUser
from app.schemas import CheckoutOut, ConfirmIn, ConfirmOut
from db.models import Payment, User

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/billing", tags=["billing"])
API = "https://api.razorpay.com/v1"


class RazorpayError(Exception):
    pass


def _auth() -> tuple[str, str]:
    s = get_settings()
    if not s.billing_enabled:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Payments are not configured yet")
    return s.razorpay_key_id, s.razorpay_key_secret.get_secret_value()


def razorpay_request(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        r = httpx.request(method, f"{API}{path}", json=body, auth=_auth(), timeout=15)
    except httpx.HTTPError as e:
        raise RazorpayError(f"network error: {e}") from e
    if r.status_code >= 400:
        raise RazorpayError(f"{r.status_code}: {r.text[:300]}")
    return r.json()


def fulfill(db: Session, link: dict[str, Any]) -> int:
    """Grant the credits for a paid Payment Link once. Returns credits added (0 if done)."""
    if link.get("status") != "paid":
        return 0
    notes = link.get("notes") or {}
    user_id = notes.get("user_id")
    try:
        credits = int(notes.get("credits", 0))
    except (TypeError, ValueError):
        credits = 0
    if not user_id or credits <= 0 or db.get(User, user_id) is None:
        log.error("payment link %s has no valid user/credits", link.get("id"))
        return 0
    db.add(
        Payment(
            user_id=user_id,
            provider="razorpay",
            provider_ref=link["id"],
            amount_minor=int(link.get("amount_paid") or link.get("amount") or 0),
            currency=str(link.get("currency") or "").lower(),
            credits=credits,
        )
    )
    try:
        db.flush()  # unique provider_ref: a second delivery stops here
    except IntegrityError:
        db.rollback()
        return 0
    add_credits(db, user_id, credits)
    db.commit()
    log.info("granted %d credits to %s (payment link %s)", credits, user_id, link["id"])
    return credits


@router.post("/checkout", response_model=CheckoutOut)
def create_checkout(user: CurrentUser) -> CheckoutOut:
    s = get_settings()
    _auth()
    body: dict[str, Any] = {
        "amount": s.plan_price_minor,
        "currency": s.plan_currency.upper(),
        "accept_partial": False,
        "description": f"{s.plan_name}: {s.plan_credits} research briefs",
        "reference_id": uuid.uuid4().hex[:32],
        "customer": {"name": (user.name or user.email)[:50], "email": user.email},
        "notify": {"sms": False, "email": False},
        "reminder_enable": False,
        "notes": {"user_id": user.id, "credits": str(s.plan_credits)},
        # Razorpay appends razorpay_payment_link_id etc. to this URL.
        "callback_url": f"{s.public_app_url}/dashboard?checkout=success",
        "callback_method": "get",
    }
    if s.razorpay_test_mode:
        # Test Mode can't simulate UPI QR/intent payments, and the QR looks like a real one
        # (people scan it with their real UPI app). Offer only methods with a test simulator.
        body["options"] = {"checkout": {"method": {"upi": False}}}
    try:
        link = razorpay_request("POST", "/payment_links", body)
    except RazorpayError as e:
        log.error("razorpay checkout failed: %s", e)
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Could not start checkout. Please try again."
        ) from e
    return CheckoutOut(url=link["short_url"])


@router.post("/confirm", response_model=ConfirmOut)
def confirm(body: ConfirmIn, user: CurrentUser, db: DB) -> ConfirmOut:
    _auth()
    try:
        link = razorpay_request("GET", f"/payment_links/{body.payment_link_id}")
    except RazorpayError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Payment not found") from e
    if (link.get("notes") or {}).get("user_id") != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Payment not found")
    if link.get("status") != "paid":
        raise HTTPException(status.HTTP_409_CONFLICT, "Payment hasn't completed yet")
    added = fulfill(db, link)
    db.refresh(user)
    return ConfirmOut(credits=user.credits, added=added)


def valid_signature(payload: bytes, signature: str, secret: str) -> bool:
    expected = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


@router.post("/webhook", include_in_schema=False)
async def webhook(request: Request, db: DB) -> dict[str, bool]:
    secret = get_settings().razorpay_webhook_secret.get_secret_value()
    if not secret:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Webhook not configured")
    payload = await request.body()
    if not valid_signature(payload, request.headers.get("x-razorpay-signature", ""), secret):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid signature")
    event = json.loads(payload)
    if event.get("event") == "payment_link.paid":
        link = ((event.get("payload") or {}).get("payment_link") or {}).get("entity") or {}
        if link.get("id"):
            fulfill(db, link)
    return {"received": True}
