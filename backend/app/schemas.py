"""API request/response models."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

Role = Literal["user", "admin"]


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    name: str | None
    role: Role
    is_active: bool
    credits: int
    created_at: datetime
    last_login_at: datetime | None


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    name: str | None = Field(default=None, max_length=120)

    @field_validator("password")
    @classmethod
    def strong_enough(cls, v: str) -> str:
        if v.lower() == v or v.upper() == v or not any(c.isdigit() for c in v):
            raise ValueError("password needs upper- and lower-case letters and a digit")
        return v


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class GoogleLoginIn(BaseModel):
    code: str = Field(min_length=10, max_length=2048)
    code_verifier: str = Field(min_length=43, max_length=128)


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=20, max_length=200)


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserOut


class RunCreate(BaseModel):
    query: str = Field(min_length=1, max_length=120)

    @field_validator("query")
    @classmethod
    def clean(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("query is empty")
        return v


class RunSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    query: str
    status: str
    ticker: str | None
    company_name: str | None
    cost_usd: float
    tokens: int
    elapsed_s: float | None
    created_at: datetime
    finished_at: datetime | None
    user_email: str | None = None  # admin listings only


class RunDetail(RunSummary):
    brief_md: str | None
    result: dict[str, Any] | None
    error: str | None


class UserAdminUpdate(BaseModel):
    role: Role | None = None
    is_active: bool | None = None
    add_credits: int | None = Field(default=None, ge=-1000, le=1000)  # negative removes


class AdminUserRow(UserOut):
    runs_total: int
    runs_today: int
    cost_usd_total: float


class PlanOut(BaseModel):
    name: str
    price_minor: int  # smallest currency unit (paise)
    currency: str
    credits: int


class UsageOut(BaseModel):
    credits: int | None  # None = unlimited (admin)
    runs_total: int
    free_runs: int  # granted once per account, for life
    billing_enabled: bool
    plan: PlanOut


class CheckoutOut(BaseModel):
    url: str


class ConfirmIn(BaseModel):
    payment_link_id: str = Field(min_length=8, max_length=64, pattern=r"^plink_[A-Za-z0-9]+$")


class ConfirmOut(BaseModel):
    credits: int
    added: int
