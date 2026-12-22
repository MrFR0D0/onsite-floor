"""Tests of the user entity and of the login rules."""

import dataclasses
import uuid

import pytest

from onsite_floor.features.auth.domain.user import LOCAL_AUTH_SOURCE, User, normalize_login


@pytest.mark.parametrize(
    ("typed", "stored"),
    [("anna", "anna"), ("ANNA", "anna"), ("  Anna ", "anna"), ("Анна", "анна")],
)
def test_the_login_is_stored_in_lower_case_without_spaces_around(typed: str, stored: str) -> None:
    """Different ways of typing the same login give one stored form."""
    assert normalize_login(typed) == stored, f"{typed!r} must become {stored!r}"


def test_a_new_user_is_active_and_local_and_has_a_new_id() -> None:
    """`create` fills what the caller should not have to: the id, the source of the password and the active flag."""
    stored_hash = "a-hash"
    first = User.create(" Anna ", stored_hash)
    second = User.create("boris", None)

    assert first.login == "anna", "the login must be normalized"
    assert first.password_hash == stored_hash, "the hash must be kept as given"
    assert first.auth_source == LOCAL_AUTH_SOURCE, "the password of a new user is checked by this service"
    assert first.is_active is True, "a new user must be active"
    assert first.must_change_password is False, "a user keeps his password unless said otherwise"
    assert User.create("viktor", None, must_change_password=True).must_change_password is True
    assert first.id != second.id, "every user must get his own id"
    assert first.id.version == 7, "the id must be a UUID version 7"
    assert isinstance(first.id, uuid.UUID), "the id must be a UUID"


def test_a_user_cannot_be_changed_only_replaced_by_a_changed_copy() -> None:
    """The entity is frozen: a change makes a new object and leaves the old one as it was."""
    user = User.create("anna", "hash")

    with pytest.raises(dataclasses.FrozenInstanceError):
        user.login = "other"  # type: ignore[misc]

    switched_off = dataclasses.replace(user, is_active=False)
    assert user.is_active is True, "the original must stay as it was"
    assert switched_off.is_active is False, "the copy must carry the change"
