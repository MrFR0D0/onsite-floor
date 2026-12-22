"""Tests of the password hashing."""

import re

import pytest

from onsite_floor.features.auth.domain.passwords import PasswordHasher, new_temporary_password

# Cheap parameters keep the tests fast; the production parameters are checked in one test of their own.
_CHEAP = {"time_cost": 1, "memory_cost": 8, "parallelism": 1}


@pytest.fixture
def hasher() -> PasswordHasher:
    """A hasher with cheap parameters."""
    return PasswordHasher(**_CHEAP)


def test_the_hash_is_not_the_password(hasher: PasswordHasher) -> None:
    """The stored string is an argon2id hash, and the password is not in it."""
    password_hash = hasher.hash("correct horse")

    assert password_hash.startswith("$argon2id$"), "the algorithm must be argon2id"
    assert "correct horse" not in password_hash, "the password must not be readable from its hash"


def test_the_same_password_gives_different_hashes(hasher: PasswordHasher) -> None:
    """Every hash has a salt of its own, so equal passwords cannot be recognised by equal hashes."""
    assert hasher.hash("correct horse") != hasher.hash("correct horse"), "the salt must be random"


@pytest.mark.parametrize("password", ["correct horse", "пароль с юникодом", "p@ss word!", ""])
def test_the_right_password_is_accepted(hasher: PasswordHasher, password: str) -> None:
    """A password that was hashed passes the check, whatever characters it has."""
    assert hasher.verify(hasher.hash(password), password) is True, f"the password {password!r} must be accepted"


@pytest.mark.parametrize("wrong", ["correct horse ", "Correct horse", "correct hors", ""])
def test_a_wrong_password_is_rejected(hasher: PasswordHasher, wrong: str) -> None:
    """Even a small difference (a space, a capital letter) makes the password wrong."""
    assert hasher.verify(hasher.hash("correct horse"), wrong) is False, f"{wrong!r} must be rejected"


@pytest.mark.parametrize("not_a_hash", ["", "plain text", "$argon2id$broken", "$2b$12$bcrypt-looking-string"])
def test_a_value_that_is_not_a_hash_is_rejected_without_an_error(hasher: PasswordHasher, not_a_hash: str) -> None:
    """A damaged or foreign value in the database means "not accepted", and does not crash the sign-in."""
    assert hasher.verify(not_a_hash, "correct horse") is False, f"{not_a_hash!r} must simply not match"


def test_a_hash_with_weaker_parameters_needs_a_rehash() -> None:
    """After the parameters are made stricter, hashes made earlier are found and can be replaced."""
    old_hash = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash("correct horse")
    stricter = PasswordHasher(time_cost=2, memory_cost=16, parallelism=1)

    assert stricter.needs_rehash(old_hash) is True, "a hash made with weaker parameters must be marked"
    assert stricter.needs_rehash(stricter.hash("correct horse")) is False, "a current hash must not be marked"


def test_the_defaults_are_the_rfc_9106_low_memory_profile() -> None:
    """The production parameters are written in the hash itself, so this test pins them down."""
    password_hash = PasswordHasher().hash("correct horse")

    assert "$argon2id$v=19$m=65536,t=3,p=4$" in password_hash, f"unexpected parameters in {password_hash}"


def test_a_dummy_check_gives_no_answer_and_does_not_fail(hasher: PasswordHasher) -> None:
    """Code that has nothing to check against can call it with any password, even an empty one."""
    hasher.check_dummy("correct horse")
    hasher.check_dummy("")


def test_a_temporary_password_is_random_easy_to_copy_and_long_enough() -> None:
    """Four groups of four, without the characters that look alike, and never the same twice."""
    passwords = {new_temporary_password() for _ in range(100)}

    assert len(passwords) == 100, "every password must be new"
    for password in passwords:
        assert re.fullmatch(r"[a-hjkmnp-z2-9]{4}(-[a-hjkmnp-z2-9]{4}){3}", password), password
