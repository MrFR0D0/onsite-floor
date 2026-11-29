"""Tests for the parameters of list endpoints."""

import pytest
from pydantic import ValidationError

from onsite_floor.core.pagination import MAX_LIMIT, PageParams


def test_defaults_are_used_when_nothing_is_given() -> None:
    """A client that sends no paging parameters gets the first 50 objects."""
    params = PageParams()

    assert params.limit == 50
    assert params.offset == 0


@pytest.mark.parametrize(("limit", "offset"), [(1, 0), (MAX_LIMIT, 0), (20, 40)])
def test_values_inside_the_bounds_are_accepted(limit: int, offset: int) -> None:
    """Both ends of the allowed range are valid."""
    params = PageParams(limit=limit, offset=offset)

    assert (params.limit, params.offset) == (limit, offset)


@pytest.mark.parametrize(
    ("field", "value"),
    [("limit", 0), ("limit", -5), ("limit", MAX_LIMIT + 1), ("offset", -1)],
)
def test_values_outside_the_bounds_are_rejected(field: str, value: int) -> None:
    """A page cannot be empty by definition, cannot exceed the maximum and cannot start before the list."""
    with pytest.raises(ValidationError, match=field):
        PageParams(**{field: value})
