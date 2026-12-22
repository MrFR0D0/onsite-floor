"""Commands for whoever runs the server: `onsite-floor create-admin` and `onsite-floor reset-password LOGIN`.

They work with the database directly, with the same settings as the service. Whoever can run them has access to the
server already, so they ask for no password.
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence

from sqlalchemy.exc import SQLAlchemyError

from onsite_floor.core.database import Database
from onsite_floor.core.exceptions import DomainException
from onsite_floor.core.settings import Settings, get_settings
from onsite_floor.features.auth.data.postgres import SqlAuthUnitOfWork
from onsite_floor.features.auth.domain.exceptions import RoleNotFoundException
from onsite_floor.features.auth.domain.interactors.create_admin import CreateAdminInteractor
from onsite_floor.features.auth.domain.interactors.reset_password import ResetPasswordInteractor
from onsite_floor.features.auth.domain.passwords import PasswordHasher
from onsite_floor.features.auth.domain.unit_of_work import AuthUnitOfWork
from onsite_floor.features.auth.domain.user import normalize_login

# The width of the column `users.login`.
_MAX_LOGIN_LENGTH = 64
_MIGRATIONS_HINT = "the migrations are applied (`alembic upgrade head`)"


def main(argv: Sequence[str] | None = None, settings: Settings | None = None) -> int:
    """Run one command.

    Args:
        argv: The words after the name of the program. Taken from the command line when omitted.
        settings: Configuration to use. Loaded from the environment when omitted.

    Returns:
        The exit code: 0 when the command did its work, 1 when it could not.
    """
    arguments = _make_parser().parse_args(argv)
    try:
        print(asyncio.run(_run_on_database(arguments, settings or get_settings())))
    except RoleNotFoundException:
        return _fail(f"there is no role `admin`. Check that {_MIGRATIONS_HINT}")
    except DomainException as error:
        return _fail(error.message)
    except (OSError, SQLAlchemyError) as error:
        # Only the kind of error is shown: its text may contain the address of the database with the password.
        kind = type(error).__name__
        return _fail(f"cannot work with the database ({kind}). Check that it is running and that {_MIGRATIONS_HINT}")
    return 0


def _make_parser() -> argparse.ArgumentParser:
    """Describe the commands."""
    parser = argparse.ArgumentParser(prog="onsite-floor", description="Commands for the administrator of the server.")
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser(
        "create-admin", help="create the first administrator and show his password; do nothing if there is one"
    )
    create.add_argument("--login", type=_login, default="admin", help="his login (default: %(default)s)")

    reset = commands.add_parser("reset-password", help="give a user a new random password and show it")
    reset.add_argument("login", type=_login, help="the login of the user")
    return parser


def _login(value: str) -> str:
    """Check a login given on the command line, and bring it to the form in which it is stored."""
    login = normalize_login(value)
    if not 1 <= len(login) <= _MAX_LOGIN_LENGTH:
        msg = "a login must have from 1 to 64 characters"
        raise argparse.ArgumentTypeError(msg)
    return login


async def _run_on_database(arguments: argparse.Namespace, settings: Settings) -> str:
    """Run the command on the database from the settings."""
    database = Database(settings)
    try:
        return await run_command(arguments, SqlAuthUnitOfWork(database.session_factory), PasswordHasher())
    finally:
        await database.dispose()


async def run_command(arguments: argparse.Namespace, uow: AuthUnitOfWork, hasher: PasswordHasher) -> str:
    """Do what the command asks for and return the text to show."""
    if arguments.command == "reset-password":
        password = await ResetPasswordInteractor(uow, hasher).execute(arguments.login)
        return _show(arguments.login, password)

    created = await CreateAdminInteractor(uow, hasher).execute(arguments.login)
    if created is None:
        return "There is an administrator already, nothing was changed."
    return _show(arguments.login, created)


def _show(login: str, password: str) -> str:
    """The text with a password that is shown only once."""
    return (
        f"Login:    {login}\n"
        f"Password: {password}\n"
        "This password is shown only once. It must be changed after the first sign-in."
    )


def _fail(reason: str) -> int:
    """Tell why the command did not work, and give the exit code."""
    print(f"Error: {reason}", file=sys.stderr)
    return 1
