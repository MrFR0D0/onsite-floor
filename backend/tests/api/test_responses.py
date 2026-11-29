"""Tests for successful answers, paging and the description of errors in the API schema."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from onsite_floor.app import create_app
from onsite_floor.core.pagination import PageQuery
from onsite_floor.core.responses import ItemResponse, PageResponse
from onsite_floor.core.settings import Settings

ERROR_SCHEMA_REF = "#/components/schemas/ErrorResponse"


class Thing(BaseModel):
    """Object returned by the test routes."""

    id: int
    name: str


THINGS = [Thing(id=number, name=f"thing-{number}") for number in range(1, 8)]


@pytest.fixture
def client() -> TestClient:
    """A client for an application with two routes that answer the way real feature routes will."""
    app = create_app(Settings(fastapi_debug_mode=False))

    @app.get("/things/{thing_id}")
    async def get_thing(thing_id: int) -> ItemResponse[Thing]:
        return ItemResponse(data=THINGS[thing_id - 1])

    @app.get("/things")
    async def list_things(params: PageQuery) -> PageResponse[Thing]:
        page = THINGS[params.offset : params.offset + params.limit]
        return PageResponse[Thing].create(page, total=len(THINGS), params=params)

    return TestClient(app)


def test_single_object_is_wrapped_in_data_with_an_empty_meta(client: TestClient) -> None:
    """One object is answered as `data`; `meta` is present even though it has nothing to say."""
    response = client.get("/things/2")

    assert response.status_code == 200
    assert response.json() == {"data": {"id": 2, "name": "thing-2"}, "meta": {}}


def test_list_without_parameters_uses_the_default_page(client: TestClient) -> None:
    """Without `limit` and `offset` the first page of 50 is returned, and `meta` says so."""
    body = client.get("/things").json()

    assert body["meta"] == {"total": 7, "limit": 50, "offset": 0}
    assert len(body["data"]) == 7


def test_list_applies_limit_and_offset(client: TestClient) -> None:
    """The requested page is cut out of the list and `meta` repeats what was applied."""
    body = client.get("/things", params={"limit": 3, "offset": 6}).json()

    assert [thing["id"] for thing in body["data"]] == [7]
    assert body["meta"] == {"total": 7, "limit": 3, "offset": 6}


def test_offset_past_the_end_is_an_empty_page_not_an_error(client: TestClient) -> None:
    """Asking for a page after the last one is legitimate and answered with no objects."""
    response = client.get("/things", params={"offset": 100})

    assert response.status_code == 200
    assert response.json() == {"data": [], "meta": {"total": 7, "limit": 50, "offset": 100}}


@pytest.mark.parametrize("limit", [1, 100])
def test_limit_bounds_are_accepted(client: TestClient, limit: int) -> None:
    """The smallest and the largest allowed page sizes work."""
    response = client.get("/things", params={"limit": limit})

    assert response.status_code == 200
    assert response.json()["meta"]["limit"] == limit


@pytest.mark.parametrize(
    ("name", "value"),
    [("limit", "0"), ("limit", "101"), ("limit", "many"), ("offset", "-1")],
)
def test_invalid_paging_parameter_is_answered_in_the_uniform_error_format(
    client: TestClient, name: str, value: str
) -> None:
    """A bad paging parameter gives 422 whose `details` names exactly that parameter."""
    response = client.get("/things", params={name: value})

    body = response.json()
    assert response.status_code == 422
    assert body["code"] == "REQUEST_INVALID"
    assert [detail["field"] for detail in body["details"]] == [name]


def test_every_invalid_parameter_is_reported_at_once(client: TestClient) -> None:
    """The client learns about all problems in one answer, not one per attempt."""
    body = client.get("/things", params={"limit": 500, "offset": -1}).json()

    assert {detail["field"] for detail in body["details"]} == {"limit", "offset"}


@pytest.fixture
def schema(client: TestClient) -> dict[str, Any]:
    """The machine-readable description of the API that /docs is drawn from."""
    spec: dict[str, Any] = client.get("/openapi.json").json()
    return spec


def test_error_shape_is_published_in_the_schema(schema: dict[str, Any]) -> None:
    """Clients and /docs can read the error format from the schema, with `details` optional."""
    error = schema["components"]["schemas"]["ErrorResponse"]

    assert set(error["properties"]) == {"message", "code", "details"}
    assert error["required"] == ["message", "code"]


@pytest.mark.parametrize("status", ["422", "500"])
def test_common_errors_are_described_for_every_route(schema: dict[str, Any], status: str) -> None:
    """Invalid request and unexpected failure are documented with our shape, not the framework's."""
    responses = schema["paths"]["/things"]["get"]["responses"]

    assert responses[status]["content"]["application/json"]["schema"] == {"$ref": ERROR_SCHEMA_REF}


def test_frameworks_own_validation_schema_is_not_published(schema: dict[str, Any]) -> None:
    """The default 422 schema describes a body this application never returns and must not be shown."""
    assert "HTTPValidationError" not in schema["components"]["schemas"]


def test_success_shape_is_published_in_the_schema(schema: dict[str, Any]) -> None:
    """A list route is described as a page: `data` plus `meta` with the paging figures."""
    ok = schema["paths"]["/things"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    page = schema["components"]["schemas"]["PageResponse_Thing_"]

    assert ok == {"$ref": "#/components/schemas/PageResponse_Thing_"}
    assert set(page["properties"]) == {"data", "meta"}
    assert set(schema["components"]["schemas"]["PageMeta"]["properties"]) == {"total", "limit", "offset"}
