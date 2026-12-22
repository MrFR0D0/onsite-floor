"""What the `auth` endpoints need, made for each request (or once, where it never changes)."""

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import APIKeyHeader

from onsite_floor.core.database import Database
from onsite_floor.core.exceptions import AuthenticationException, AuthorizationException
from onsite_floor.core.settings import Settings
from onsite_floor.core.utils import utc_now
from onsite_floor.features.auth.data.postgres import SqlAuthUnitOfWork
from onsite_floor.features.auth.domain.exceptions import PasswordChangeRequiredException
from onsite_floor.features.auth.domain.interactors.authenticate import AuthenticateInteractor
from onsite_floor.features.auth.domain.login_throttle import LoginThrottle
from onsite_floor.features.auth.domain.passwords import PasswordHasher
from onsite_floor.features.auth.domain.permissions import check_permission_code, is_allowed
from onsite_floor.features.auth.domain.session import Session, SessionPolicy
from onsite_floor.features.auth.domain.tokens import csrf_token_for
from onsite_floor.features.auth.domain.unit_of_work import AuthUnitOfWork
from onsite_floor.features.auth.domain.user import User
from onsite_floor.features.auth.presentation.cookies import read_session_token
from onsite_floor.features.auth.presentation.exceptions import CsrfTokenInvalidException


def get_app_settings(request: Request) -> Settings:
    """The settings the application was started with."""
    settings: Settings = request.app.state.settings
    return settings


def get_auth_unit_of_work(request: Request) -> SqlAuthUnitOfWork:
    """Give a request its own unit of work on the database of the application."""
    database: Database = request.app.state.database
    return SqlAuthUnitOfWork(database.session_factory)


@lru_cache
def get_password_hasher() -> PasswordHasher:
    """The one hasher of the application. It is kept: it makes its "dummy" hash only once, on the first use."""
    return PasswordHasher()


def get_session_policy(settings: Annotated[Settings, Depends(get_app_settings)]) -> SessionPolicy:
    """The rules of the lifetime of a session, from the settings."""
    return SessionPolicy(
        idle_timeout=timedelta(minutes=settings.session_idle_timeout_minutes),
        max_age=timedelta(minutes=settings.session_max_age_minutes),
    )


def get_login_throttle(settings: Annotated[Settings, Depends(get_app_settings)]) -> LoginThrottle:
    """The rules of the pauses after wrong attempts to sign in, from the settings."""
    return LoginThrottle(
        attempts_before_pause=settings.login_attempts_before_pause,
        max_pause=timedelta(minutes=settings.login_max_pause_minutes),
    )


def get_clock() -> Callable[[], datetime]:
    """The clock of the application. Tests replace it to make time pass without waiting."""
    return utc_now


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
AuthUnitOfWorkDep = Annotated[AuthUnitOfWork, Depends(get_auth_unit_of_work)]
PasswordHasherDep = Annotated[PasswordHasher, Depends(get_password_hasher)]
SessionPolicyDep = Annotated[SessionPolicy, Depends(get_session_policy)]
LoginThrottleDep = Annotated[LoginThrottle, Depends(get_login_throttle)]
ClockDep = Annotated[Callable[[], datetime], Depends(get_clock)]


CSRF_HEADER = "X-CSRF-Token"
# This checks nothing (`verify_csrf_token` does): it describes the header in the documentation of the API, which gives
# the page /docs its button "Authorize". Without it nothing but reading could be tried there.
csrf_header_in_docs = Depends(
    APIKeyHeader(
        name=CSRF_HEADER,
        scheme_name="CSRF token",
        description="The `csrf_token` that `/api/auth/login` returns. Every request that changes something needs it.",
        auto_error=False,
    )
)
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def verify_csrf_token(request: Request, token: str) -> None:
    """Check that a request that changes something carries the CSRF token of the session.

    Requests that only read (`GET`, `HEAD`, `OPTIONS`) are not checked: they change nothing.

    Raises:
        CsrfTokenInvalidException: When the header `X-CSRF-Token` is missing or is not the token of this session.
    """
    if request.method in _SAFE_METHODS:
        return
    supplied = request.headers.get(CSRF_HEADER, "")
    # `compare_digest` takes the same time wherever the two strings differ, so the answer does not help to guess.
    if not secrets.compare_digest(supplied.encode(), csrf_token_for(token).encode()):
        raise CsrfTokenInvalidException


@dataclass(frozen=True, slots=True)
class CurrentUser:
    """Who is making the request, as an endpoint sees it.

    Attributes:
        user: The signed-in user.
        session: His session.
        csrf_token: The CSRF token of the session, to hand to his page.
        permissions: Everything his roles allow.
    """

    user: User
    session: Session
    csrf_token: str
    permissions: frozenset[str]


async def get_session_user(
    request: Request,
    settings: SettingsDep,
    uow: AuthUnitOfWorkDep,
    policy: SessionPolicyDep,
    now: ClockDep,
    _csrf_token: Annotated[str | None, csrf_header_in_docs],
) -> CurrentUser:
    """Find out who is making the request, and make sure that a request that changes something is really his.

    It lets in a user who must change his password too, so it is only for the few endpoints he needs for that. All
    others use `CurrentUserDep`.

    Raises:
        AuthenticationException: When there is no cookie, or its session is unknown, over, or of a switched off user.
        CsrfTokenInvalidException: When the request changes something and has no right CSRF token.
    """
    token = read_session_token(request, settings)
    if token is None:
        raise AuthenticationException
    authenticated = await AuthenticateInteractor(uow, policy, now).execute(token)
    verify_csrf_token(request, token)
    return CurrentUser(
        user=authenticated.user,
        session=authenticated.session,
        csrf_token=csrf_token_for(token),
        permissions=authenticated.permissions,
    )


SessionUserDep = Annotated[CurrentUser, Depends(get_session_user)]
"""The signed-in user, even one who still has to change his password. Use `CurrentUserDep` unless you need just this."""


def get_current_user(current: SessionUserDep) -> CurrentUser:
    """Let in a signed-in user who may work.

    Every endpoint that asks for `CurrentUserDep` gets all the checks at once, so a feature cannot forget one.

    Raises:
        PasswordChangeRequiredException: When he has to change his password first.
    """
    if current.user.must_change_password:
        raise PasswordChangeRequiredException
    return current


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]
"""The parameter of an endpoint that only a signed-in user may call: it receives who is calling."""


def require_permission(code: str) -> Callable[[CurrentUser], CurrentUser]:
    """Make a dependency that lets in only a signed-in user who has the permission.

        @router.post("/machines")
        async def add_machine(current: Annotated[CurrentUser, Depends(require_permission("equipment.write"))]): ...

    It is built on `CurrentUserDep`, so a user who is not signed in gets 401, and the CSRF token is checked too.

    Args:
        code: The permission, for example `equipment.write`.

    Raises:
        ValueError: When the code is written wrongly. It happens when the application starts, not on a request.
    """
    check_permission_code(code)

    def check(current: CurrentUserDep) -> CurrentUser:
        if not is_allowed(current.permissions, code):
            message = f"Permission required: {code}"
            raise AuthorizationException(message)
        return current

    return check
