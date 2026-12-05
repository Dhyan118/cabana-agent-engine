"""Manage sign-in accounts from the command line.

    python -m app.users create you@example.com --name "Cam"     # prompts for a password
    python -m app.users set-password you@example.com
    python -m app.users list
    python -m app.users deactivate someone@example.com

In Docker: docker compose exec api python -m app.users create you@example.com
Pass --password to skip the prompt (avoid it on shared machines: it lands in shell history).
"""

import argparse
import getpass
import sys

from sqlalchemy import select

from app.db import SessionLocal
from app.models import User
from app.services.auth import AuthError, create_user, get_user_by_email, set_password


def _password(args: argparse.Namespace) -> str:
    if args.password:
        return args.password
    first = getpass.getpass("New password (8+ characters): ")
    if first != getpass.getpass("Repeat password: "):
        raise AuthError("Passwords do not match.")
    return first


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.users", description="Manage Cabana sign-in accounts.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create", help="create an account")
    c.add_argument("email")
    c.add_argument("--name", default="")
    c.add_argument("--password")
    p = sub.add_parser("set-password", help="reset an account's password")
    p.add_argument("email")
    p.add_argument("--password")
    sub.add_parser("list", help="list accounts")
    d = sub.add_parser("deactivate", help="block an account from signing in")
    d.add_argument("email")
    args = parser.parse_args(argv)

    with SessionLocal() as db:
        try:
            if args.cmd == "create":
                user = create_user(db, args.email, _password(args), args.name)
                print(f"created {user.email}")
            elif args.cmd == "list":
                for u in db.scalars(select(User).order_by(User.id)):
                    state = "active" if u.is_active else "inactive"
                    print(f"{u.id:>3}  {u.email:40s} {state:9s} last sign-in: {u.last_login_at or 'never'}")
            else:
                user = get_user_by_email(db, args.email)
                if user is None:
                    raise AuthError(f"No user with email {args.email}.")
                if args.cmd == "set-password":
                    set_password(db, user, _password(args))
                    user.is_active = True
                    db.commit()
                    print(f"password updated for {user.email}")
                else:
                    user.is_active = False
                    db.commit()
                    print(f"deactivated {user.email}")
        except AuthError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
