"""
CLI utility to securely create the first Admin user in ALFA Care without hardcoded credentials.
Usage:
    python -m app.cli.bootstrap_admin --username <username> --full-name "<Full Name>"
"""
import argparse
import sys
from app.core.database import SessionLocal
from app.models.models import User
from app.services.auth_service import bootstrap_first_admin


def main() -> int:
    parser = argparse.ArgumentParser(description="Create the first Admin user in ALFA Care.")
    parser.add_argument("--username", required=True, help="Admin login username (normalized lowercase)")
    parser.add_argument("--full-name", required=True, help="Admin display name")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        if db.query(User).count() > 0:
            print("Error: Users already exist. First-admin bootstrap is locked.", file=sys.stderr)
            return 1
        user = bootstrap_first_admin(db, username=args.username, full_name=args.full_name)
        print(f"Created initial Admin user: id={user.id}, username={user.username}, role={user.role}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
