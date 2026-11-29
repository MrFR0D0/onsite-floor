"""Shapes of the answers the API gives.

A successful answer always has `data` (the result) and `meta` (information about the answer itself).
`meta` is empty until there is something to say; for a page of a list it holds the paging figures.
An unsuccessful answer is described by `ErrorResponse`.
"""

from typing import Self

from pydantic import BaseModel, Field

from onsite_floor.core.pagination import PageParams


class Meta(BaseModel):
    """Information about the answer itself. Empty for now; subclasses add fields."""


class PageMeta(Meta):
    """Paging figures that accompany one page of a list."""

    total: int = Field(ge=0, description="How many objects match the request over all pages")
    limit: int = Field(description="The page size that was applied")
    offset: int = Field(description="How many objects were skipped from the start of the list")


class ItemResponse[T](BaseModel):
    """A successful answer with one object."""

    data: T
    meta: Meta = Field(default_factory=Meta)


class PageResponse[T](BaseModel):
    """A successful answer with one page of a list."""

    data: list[T]
    meta: PageMeta

    @classmethod
    def create(cls, items: list[T], total: int, params: PageParams) -> Self:
        """Build the answer so that `meta` always repeats the parameters the page was cut with."""
        return cls(data=items, meta=PageMeta(total=total, limit=params.limit, offset=params.offset))


class ErrorDetail(BaseModel):
    """One problem found in a request."""

    field: str = Field(description="Name of the offending field, for example `limit` or `items.0.qty`")
    message: str = Field(description="What is wrong with it")


class ErrorResponse(BaseModel):
    """An unsuccessful answer: the same shape for every error the API can produce."""

    message: str = Field(description="Human-readable text for developers and logs")
    code: str = Field(description="Stable identifier of the error; clients choose their own text by it")
    details: list[ErrorDetail] | None = Field(None, description="Present only for an invalid request")
