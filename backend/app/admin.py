"""Local operator bootstrap. No HTTP password setup or default accounts."""
import argparse
import getpass
import re

from sqlalchemy import text

from .database import connect_engine, verify_instance
from .security import PASSWORDS, ROLES


def provision(login, password, role="admin"):
    """仅创建本地账号。非管理员初始没有主机授权。"""
    if role not in ROLES:
        raise ValueError("Unknown role")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", login) or not 14 <= len(password) <= 128:
        raise ValueError("Use a valid login and 14-128 character password")
    engine = connect_engine(migration=True)
    try:
        with engine.begin() as db:
            verify_instance(db)
            db.execute(text("""INSERT INTO users (login,password_hash,role)
                             VALUES (:login,:password,:role)"""),
                       dict(login=login, password=PASSWORDS.hash(password), role=role))
    finally:
        engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("login")
    parser.add_argument("--role", choices=ROLES, default="admin",
                        help="Account role (default: admin for existing bootstrap commands)")
    args = parser.parse_args()
    password = getpass.getpass("New account password (14-128 characters): ")
    if password != getpass.getpass("Confirm: "):
        raise SystemExit("Passwords do not match")
    provision(args.login, password, args.role)
    print("Account created:", args.role)
