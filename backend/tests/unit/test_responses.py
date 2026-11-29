"""Tests for the shapes of the answers the API gives."""

import pytest
from pydantic import BaseModel, ValidationError

from onsite_floor.core.pagination import PageParams
from onsite_floor.core.responses import ItemResponse, PageMeta, PageResponse


class Thing(BaseModel):
    """A small object to put into the answers."""

    id: int


def test_item_response_wraps_the_object_and_has_an_empty_meta() -> None:
    """One object is always answered as `data`, with an empty `meta` that is still present."""
    response = ItemResponse[Thing](data=Thing(id=1))

    assert response.model_dump() == {"data": {"id": 1}, "meta": {}}


def test_page_response_repeats_the_paging_parameters_in_meta() -> None:
    """`meta` is filled from the same parameters the page was cut with, so the two cannot disagree."""
    params = PageParams(limit=2, offset=4)

    response = PageResponse[Thing].create([Thing(id=5), Thing(id=6)], total=7, params=params)

    assert response.model_dump() == {
        "data": [{"id": 5}, {"id": 6}],
        "meta": {"total": 7, "limit": 2, "offset": 4},
    }


def test_page_meta_rejects_a_negative_total() -> None:
    """The number of matching objects cannot be negative."""
    with pytest.raises(ValidationError, match="total"):
        PageMeta(total=-1, limit=50, offset=0)
