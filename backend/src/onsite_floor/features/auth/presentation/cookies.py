"""The cookie that holds the session token.

It is a matter of HTTP and of the browser, so it lives here and not in the rules of the feature.
"""

from typing import Any

from fastapi import Request, Response

from onsite_floor.core.settings import Settings
from onsite_floor.features.auth.domain.session import SessionPolicy

_SECURE_COOKIE_NAME = "__Host-session"
_PLAIN_COOKIE_NAME = "session"


def session_cookie_name(settings: Settings) -> str:
    """The name of the cookie with the session token.

    The prefix `__Host-` makes the browser refuse the cookie unless it is `Secure`, has `Path=/` and has no `Domain`:
    no other site or subdomain can set or replace it. A cookie that is not `Secure` cannot carry the prefix.
    """
    return _SECURE_COOKIE_NAME if settings.cookie_secure else _PLAIN_COOKIE_NAME


def _cookie_options(settings: Settings) -> dict[str, Any]:
    """What the session cookie must always have, for setting it and for removing it."""
    return {
        "key": session_cookie_name(settings),
        "path": "/",  # required by the `__Host-` prefix
        "secure": settings.cookie_secure,
        # JavaScript on the page cannot read the token, so a script injected into the page cannot steal it.
        "httponly": True,
        # The browser does not send the cookie with a request that another site makes (a form, an image), except a
        # plain link that the user follows. It is the first line of defense against forged requests.
        "samesite": "lax",
    }


def set_session_cookie(response: Response, settings: Settings, policy: SessionPolicy, token: str) -> None:
    """Hand the token to the browser. The cookie lives as long as a session can: not longer."""
    response.set_cookie(value=token, max_age=int(policy.max_age.total_seconds()), **_cookie_options(settings))


def clear_session_cookie(response: Response, settings: Settings) -> None:
    """Tell the browser to drop the cookie."""
    response.delete_cookie(**_cookie_options(settings))


def read_session_token(request: Request, settings: Settings) -> str | None:
    """The token that the browser sent in the session cookie, if it sent one."""
    return request.cookies.get(session_cookie_name(settings)) or None
