"""Tests of the session tokens."""

import re

from onsite_floor.features.auth.domain.tokens import csrf_token_for, hash_token, new_token


def test_a_token_is_long_random_and_safe_for_a_cookie() -> None:
    """32 random bytes written with letters, digits, `-` and `_`; two tokens are never the same."""
    first, second = new_token(), new_token()

    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", first), f"unexpected token form: {first!r}"
    assert first != second, "every token must be different"


def test_the_hash_is_the_known_sha256_in_hexadecimal() -> None:
    """The hash is the standard SHA-256: the value for "abc" is the one every description of the algorithm gives."""
    expected = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"

    assert hash_token("abc") == expected, "hash_token must be SHA-256 in hexadecimal form"


def test_the_hash_does_not_contain_the_token_and_is_always_the_same_for_it() -> None:
    """The same token always gives the same hash (so it can be looked up), and the token cannot be read from it."""
    token = new_token()

    assert hash_token(token) == hash_token(token), "the hash of a token must not change"
    assert token not in hash_token(token), "the token must not be readable from its hash"
    assert len(hash_token(token)) == 64, "the stored string must fit the 64 characters of the column"


def test_the_csrf_token_follows_from_the_session_token_and_reveals_nothing_about_it() -> None:
    """The same session token gives the same CSRF token, which is not the stored hash and hides the token."""
    token = new_token()

    assert csrf_token_for(token) == csrf_token_for(token), "the CSRF token of a session must not change"
    assert csrf_token_for(token) != csrf_token_for(new_token()), "every session must have its own"
    assert csrf_token_for(token) != hash_token(token), (
        "it must not equal the stored hash, which is not a secret of the browser"
    )
    assert token not in csrf_token_for(token), "the session token must not be readable from it"
    assert len(csrf_token_for(token)) == 64, "SHA-256 in hexadecimal form"
