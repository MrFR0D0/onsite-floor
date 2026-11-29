"""Parameters of list endpoints: how a client asks for one page of a long list."""

from typing import Annotated

from fastapi import Query
from pydantic import BaseModel, Field

DEFAULT_LIMIT = 50
MAX_LIMIT = 100


class PageParams(BaseModel):
    """Query parameters of a list endpoint, for example `?limit=20&offset=40`."""

    limit: int = Field(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="How many objects to return at most")
    offset: int = Field(0, ge=0, description="How many objects to skip from the start of the list")


# Declare `params: PageQuery` in an endpoint to receive the validated parameters.
PageQuery = Annotated[PageParams, Query()]
