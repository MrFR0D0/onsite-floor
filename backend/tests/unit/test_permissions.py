"""Tests of the rules of permissions."""

import pytest

from onsite_floor.features.auth.domain.permissions import check_permission_code, is_allowed


@pytest.mark.parametrize(
    ("permissions", "expected"),
    [
        ({"equipment.write"}, True),
        ({"*"}, True),
        ({"equipment.read", "events.write"}, False),
        (set(), False),
    ],
    ids=["exactly this one", "everything", "only others", "none"],
)
def test_what_the_permissions_allow(permissions: set[str], *, expected: bool) -> None:
    """Only the very same code or `*` lets the user in: `equipment.read` does not give `equipment.write`."""
    assert is_allowed(permissions, "equipment.write") is expected


@pytest.mark.parametrize("code", ["equipment.write", "shift_plan.read", "a1.b2"])
def test_a_well_written_code_is_accepted(code: str) -> None:
    """The usual codes pass without an error."""
    check_permission_code(code)


@pytest.mark.parametrize("code", ["", "*", "read", "Equipment.write", "equipment.", ".write", "a.b.c", "a.b\n"])
def test_a_badly_written_code_is_refused(code: str) -> None:
    """A typo is found when the application starts; `*` cannot be asked for."""
    with pytest.raises(ValueError, match="must look like"):
        check_permission_code(code)
