"""Shapes of the requests and answers of the `auth` endpoints."""

import uuid
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from onsite_floor.features.auth.domain.user import User

# A password is hashed at a cost of tens of milliseconds and of memory, so the length that a request may carry is
# limited: a megabyte of "password" must be refused before any work is done. The limit is far above any real password.
MAX_PASSWORD_LENGTH = 1024
MAX_LOGIN_LENGTH = 64


class LoginRequest(BaseModel):
    """What a person types to sign in."""

    model_config = ConfigDict(extra="forbid")

    # PostgreSQL cannot take a zero byte in a text: without the pattern such a login would end in an error 500.
    login: str = Field(min_length=1, max_length=MAX_LOGIN_LENGTH, pattern=r"^[^\x00]*$")
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class ChangePasswordRequest(BaseModel):
    """What a signed-in user types to change his password. How long it must be is decided by the rules, not here."""

    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    new_password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class UserResponse(BaseModel):
    """A user as the API shows him. It never carries anything about his password."""

    id: uuid.UUID
    login: str

    @classmethod
    def from_user(cls, user: User) -> Self:
        """Take the fields that may be shown."""
        return cls(id=user.id, login=user.login)


class SignedInUserResponse(UserResponse):
    """The user who is signed in, with what his page needs to go on.

    `csrf_token` must be sent back with every change. When `must_change_password` is true, the page must show the form
    for a new password: every other endpoint refuses until it is changed.
    """

    csrf_token: str
    must_change_password: bool

    @classmethod
    def from_user_and_csrf_token(cls, user: User, csrf_token: str) -> Self:
        """Take the fields that may be shown, and the token."""
        return cls(id=user.id, login=user.login, csrf_token=csrf_token, must_change_password=user.must_change_password)
