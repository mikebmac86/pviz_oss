# SPDX-License-Identifier: AGPL-3.0-only
# backend/scripts/bootstrap_admin.py
from __future__ import annotations

import argparse
import sys
from typing import Optional

from sqlalchemy import select, func

# IMPORTANT:
# Run this as a module:  python -m scripts.bootstrap_admin
# so "db" and "s0" import correctly from /app.
from db import SessionLocal
from s0 import audit
from s0.models import User
from s0.normalization import InvalidEmail, normalize_email


def _count_admins(session) -> int:
    # Works even if User model changes as long as is_admin exists.
    return session.execute(
        select(func.count()).select_from(User).where(User.is_admin.is_(True))
    ).scalar_one()


def _find_user(session, email: Optional[str], user_id: Optional[str]):
    q = select(User)
    if email:
        try:
            q = q.where(User.email_normalized == normalize_email(email))
        except InvalidEmail:
            return None
    elif user_id:
        q = q.where(User.id == user_id)
    else:
        raise ValueError("Must provide --email or --user-id")
    return session.execute(q).scalar_one_or_none()


def main() -> int:
    p = argparse.ArgumentParser(
        description="Safely grant admin to a user (bootstrap-friendly)."
    )
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--email", type=str, help="User email to promote")
    g.add_argument("--user-id", type=str, help="User UUID to promote")

    p.add_argument(
        "--force",
        action="store_true",
        help="Allow granting admin even if an admin already exists",
    )
    p.add_argument(
        "--allow-unverified",
        action="store_true",
        help="Allow making admin even if user is not verified (if field exists)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would happen, but do not change the DB",
    )
    p.add_argument(
        "--yes",
        action="store_true",
        help="Required to actually write changes",
    )

    args = p.parse_args()

    if not args.dry_run and not args.yes:
        print("Refusing to modify DB without --yes. Use --dry-run to preview.", file=sys.stderr)
        return 2

    session = SessionLocal()
    try:
        admins = _count_admins(session)
        if admins > 0 and not args.force:
            print(
                f"Refusing: there is already at least one admin (count={admins}). "
                f"Re-run with --force if you really mean it.",
                file=sys.stderr,
            )
            return 3

        user = _find_user(session, args.email, args.user_id)
        if not user:
            print("No matching user found.", file=sys.stderr)
            return 4

        # If your model has is_verified, enforce it unless overridden.
        if hasattr(user, "is_verified") and getattr(user, "is_verified") is False and not args.allow_unverified:
            print(
                "Refusing: user is not verified. Re-run with --allow-unverified to override.",
                file=sys.stderr,
            )
            return 5

        # Idempotent
        if getattr(user, "is_admin", False) is True:
            print(f"User already admin: id={user.id} email={getattr(user, 'email', None)}")
            return 0

        print("TARGET USER")
        print(f"  id:    {user.id}")
        print(f"  email: {getattr(user, 'email', None)}")
        if hasattr(user, "is_verified"):
            print(f"  verified: {getattr(user, 'is_verified')}")
        print()
        print(f"Existing admins: {admins}")
        print("Action: set is_admin = true")
        print(f"Mode: {'DRY RUN' if args.dry_run else 'WRITE'}")

        if args.dry_run:
            return 0

        user.is_admin = True
        session.add(user)
        audit.record(session, "account.admin_granted", target_user_id=user.id,
                     details={"via": "scripts.bootstrap_admin", "existing_admins": admins})
        session.commit()
        print("✅ Done. Admin granted.")
        return 0

    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
