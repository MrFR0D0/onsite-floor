"""Session tokens: making them and hiding them for storage.

A token is a long random string that the browser holds after signing in; whoever has it is the user. Only its hash is
stored, so that a stolen copy of the database does not give anyone a working token. A fast hash (SHA-256) is enough,
unlike for passwords: a token is 32 random bytes, there is nothing to guess, so a slow hash would only cost time on
every request.
"""

import hashlib
import secrets

_TOKEN_BYTES = 32


def new_token() -> str:
    """Make a new token: 32 random bytes written with the characters that are safe in a cookie (43 characters)."""
    return secrets.token_urlsafe(_TOKEN_BYTES)


def hash_token(token: str) -> str:
    """Make the string that is stored instead of the token: SHA-256 in hexadecimal form (64 characters)."""
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token_for(token: str) -> str:
    """Make the CSRF token that belongs to a session token.

    A page of another site can make the browser send a request with the session cookie, but it cannot read anything
    from our answers, and the cookie itself is hidden from scripts. So a second value, which only our own pages know,
    proves that a request really comes from them: the answer to signing in carries it, and the page sends it back in
    a header of every request that changes something.

    The value is made from the session token (SHA-256 with a prefix that sets it apart from the stored hash), so it
    needs no column of its own, and it cannot be worked out from the stored hash: that is a hash of the token alone.
    """
    return hashlib.sha256(b"csrf:" + token.encode()).hexdigest()
