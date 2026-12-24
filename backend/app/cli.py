"""Admin CLI.

  python -m app.cli create-admin --email you@company.com [--name "Your Name"]
  python -m app.cli set-role --email someone@company.com --role admin|user

The password is read from ADMIN_PASSWORD or prompted (never passed as an argument,
so it doesn't land in shell history).
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from pydantic import ValidationError
from sqlalchemy import select

from app.schemas import RegisterIn
from app.security import hash_password
from db.models import User
from db.session import get_sessionmaker


def _password() -> str:
    pw = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Password: ")
    if not os.environ.get("ADMIN_PASSWORD") and pw != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match")
    return pw


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-admin")
    c.add_argument("--email", required=True)
    c.add_argument("--name")
    r = sub.add_parser("set-role")
    r.add_argument("--email", required=True)
    r.add_argument("--role", choices=["user", "admin"], required=True)
    args = p.parse_args(argv)

    with get_sessionmaker()() as db:
        email = args.email.lower()
        user = db.scalar(select(User).where(User.email == email))
        if args.cmd == "create-admin":
            pw = _password()
            try:
                RegisterIn(email=email, password=pw)  # same policy as the API
            except ValidationError as e:
                sys.exit("Invalid: " + "; ".join(err["msg"] for err in e.errors()))
            if user:
                user.role, user.password_hash, user.is_active = "admin", hash_password(pw), True
                print(f"Updated existing user {email} -> admin")
            else:
                db.add(
                    User(email=email, name=args.name, role="admin", password_hash=hash_password(pw))
                )
                print(f"Created admin {email}")
        else:
            if not user:
                sys.exit(f"No user {email}")
            user.role = args.role
            print(f"{email} -> {args.role}")
        db.commit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
