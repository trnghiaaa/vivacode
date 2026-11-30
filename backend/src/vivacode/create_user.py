import argparse
import getpass
import sys
from collections.abc import Sequence

from sqlalchemy.orm import Session

from vivacode.config import get_settings
from vivacode.db import configure_database, get_session_factory
from vivacode.errors import AppError
from vivacode.main import configure_logging
from vivacode.models.users import USER_ROLES
from vivacode.services.auth import create_user


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Create a VivaCode user account.")
    parser.add_argument(
        "--role",
        required=True,
        choices=USER_ROLES,
        help="Account role (lecturer, tutor, or student).",
    )
    parser.add_argument(
        "--email",
        default=None,
        help="User email address (prompted interactively if omitted).",
    )
    parser.add_argument(
        "--name",
        default=None,
        help="User display name (prompted interactively if omitted).",
    )
    return parser


def run_create_user(
    argv: Sequence[str] | None = None,
    *,
    session: Session | None = None,
) -> int:
    """Parse CLI args, prompt securely for password, and create a user."""
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    email = args.email if args.email is not None else input("Email: ")
    display_name = args.name if args.name is not None else input("Display name: ")

    password = getpass.getpass("Password: ")
    confirm = getpass.getpass("Confirm password: ")
    if password != confirm:
        print("Error: Passwords do not match.", file=sys.stderr)
        return 1

    owns_session = session is None
    if owns_session:
        configure_logging()
        settings = get_settings()
        configure_database(settings.database_url)
        db_session = get_session_factory()()
    else:
        db_session = session

    try:
        user = create_user(
            db_session,
            email=email,
            display_name=display_name,
            role=args.role,
            password=password,
        )
    except AppError as exc:
        if owns_session:
            db_session.rollback()
        print(f"Error: {exc.message}", file=sys.stderr)
        if exc.fields:
            for field, msg in exc.fields.items():
                print(f"  {field}: {msg}", file=sys.stderr)
        return 1
    finally:
        if owns_session:
            db_session.close()

    print(f"Created {user.role} account (id={user.id}).")
    return 0


def main() -> None:
    """CLI entrypoint for `python -m vivacode.create_user`."""
    sys.exit(run_create_user())


if __name__ == "__main__":
    main()
