"""Create a superuser account + UserProfile from the CLI.

Usage:
    python scripts/create_superuser.py --email admin@example.com --username admin --first-name Admin --last-name User --password secret
    python scripts/create_superuser.py  # interactive prompt
"""
import argparse
import asyncio
from getpass import getpass
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models import Account, UserProfile
from app.security import hash_password


async def create_superuser(
    email: str,
    username: str,
    first_name: str,
    last_name: str,
    password: str,
    phone_number: str = "",
) -> None:
    email = email.strip().lower()
    async with AsyncSessionLocal() as db:
        existing = (
            await db.execute(select(Account).where(Account.email == email))
        ).scalar_one_or_none()
        if existing:
            print(f"Account with email '{email}' already exists (id={existing.id}).")
            return

        user = Account(
            email=email,
            username=username.strip(),
            first_name=first_name.strip(),
            last_name=last_name.strip(),
            phone_number=phone_number.strip(),
            password_hash=hash_password(password),
            is_admin=True,
            is_staff=True,
            is_active=True,
            is_superadmin=True,
        )
        db.add(user)
        await db.flush()
        db.add(UserProfile(user_id=user.id))
        await db.commit()
        print(f"Superuser '{email}' created successfully (id={user.id}).")


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a superuser account.")
    parser.add_argument("--email")
    parser.add_argument("--username")
    parser.add_argument("--first-name", dest="first_name")
    parser.add_argument("--last-name", dest="last_name")
    parser.add_argument("--phone", default="")
    parser.add_argument("--password")
    args = parser.parse_args()

    email = args.email or input("Email: ").strip()
    username = args.username or input("Username: ").strip() or email.split("@")[0]
    first_name = args.first_name or input("First name: ").strip()
    last_name = args.last_name or input("Last name: ").strip()
    password = args.password or getpass("Password: ")

    if not email or not password:
        raise SystemExit("Email and password are required.")

    asyncio.run(
        create_superuser(
            email=email,
            username=username,
            first_name=first_name,
            last_name=last_name,
            password=password,
            phone_number=args.phone,
        )
    )


if __name__ == "__main__":
    main()
