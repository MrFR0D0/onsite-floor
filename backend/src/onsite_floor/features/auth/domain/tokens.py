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
