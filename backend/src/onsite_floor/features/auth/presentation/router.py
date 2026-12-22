"""The endpoints of the `auth` feature: signing in, signing out and asking who is signed in."""

from typing import Any

from fastapi import APIRouter, Request, Response

from onsite_floor.core.responses import ErrorResponse, ItemResponse
from onsite_floor.features.auth.domain.sign_in import SignInInteractor
from onsite_floor.features.auth.domain.sign_out import SignOutInteractor
from onsite_floor.features.auth.domain.tokens import csrf_token_for
from onsite_floor.features.auth.presentation.cookies import clear_session_cookie, read_session_token, set_session_cookie
from onsite_floor.features.auth.presentation.dependencies import (
    AuthUnitOfWorkDep,
    ClockDep,
    CurrentUserDep,
    LoginThrottleDep,
    PasswordHasherDep,
    SessionPolicyDep,
    SettingsDep,
    verify_csrf_token,
)
from onsite_floor.features.auth.presentation.schemas import LoginRequest, SignedInUserResponse

router = APIRouter(prefix="/api/auth", tags=["auth"])

_UNAUTHENTICATED: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "Not signed in (`AUTHENTICATION_REQUIRED`)"},
}

# An answer that carries who the user is, or a token, must not be kept by the browser or by a proxy on the way.
_NO_STORE = {"Cache-Control": "no-store"}


@router.post(
    "/login",
    summary="Sign in",
    responses={
        401: {"model": ErrorResponse, "description": "Wrong login or password (`INVALID_CREDENTIALS`)"},
        429: {
            "model": ErrorResponse,
            "description": "Too many wrong attempts (`TOO_MANY_FAILED_LOGINS`); `Retry-After` says how long to wait",
            "headers": {"Retry-After": {"description": "Seconds to wait", "schema": {"type": "integer"}}},
        },
    },
)
async def login(
    body: LoginRequest,
    response: Response,
    settings: SettingsDep,
    uow: AuthUnitOfWorkDep,
    hasher: PasswordHasherDep,
    policy: SessionPolicyDep,
    throttle: LoginThrottleDep,
    now: ClockDep,
) -> ItemResponse[SignedInUserResponse]:
    """Check the login and the password. On success the session cookie is set and the user is returned."""
    signed_in = await SignInInteractor(uow, hasher, policy, throttle, now).execute(body.login, body.password)
    set_session_cookie(response, settings, policy, signed_in.token)
    response.headers.update(_NO_STORE)
    csrf_token = csrf_token_for(signed_in.token)
    return ItemResponse(data=SignedInUserResponse.from_user_and_csrf_token(signed_in.user, csrf_token))


@router.post(
    "/logout",
    status_code=204,
    summary="Sign out",
    responses={
        403: {"model": ErrorResponse, "description": "The CSRF token is missing or wrong (`CSRF_TOKEN_INVALID`)"}
    },
)
async def logout(request: Request, response: Response, settings: SettingsDep, uow: AuthUnitOfWorkDep) -> None:
    """End the session of the cookie and remove the cookie. Signing out when not signed in is not an error."""
    token = read_session_token(request, settings)
    if token is not None:
        # Signing out changes something, so a request that carries a session must prove that it is the user's own.
        verify_csrf_token(request, token)
        await SignOutInteractor(uow).execute(token)
    clear_session_cookie(response, settings)
    response.headers.update(_NO_STORE)


@router.get("/me", summary="Who is signed in", responses=_UNAUTHENTICATED)
async def me(current: CurrentUserDep, response: Response) -> ItemResponse[SignedInUserResponse]:
    """The user of the session cookie, with the CSRF token that his page must send with every change."""
    response.headers.update(_NO_STORE)
    return ItemResponse(data=SignedInUserResponse.from_user_and_csrf_token(current.user, current.csrf_token))
