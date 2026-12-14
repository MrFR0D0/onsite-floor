"""Tests for the unit of work that need no running database."""

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from onsite_floor.core.database import Database
from onsite_floor.core.settings import Settings
from onsite_floor.core.unit_of_work import SqlUnitOfWork, UnitOfWork, UnitOfWorkDep

# Nothing listens on this port, so any test that accidentally opens a connection fails at once.
UNREACHABLE = Settings(database_url="postgresql+asyncpg://nobody:nopass@127.0.0.1:1/nothing")  # type: ignore[arg-type]


def make_unit_of_work() -> tuple[SqlUnitOfWork, AsyncMock]:
    """A unit of work over a session that records what is done with it."""
    session = AsyncMock(spec=AsyncSession)
    return SqlUnitOfWork(lambda: session), session


async def fail_inside_the_block(unit_of_work: SqlUnitOfWork) -> None:
    """Run a block that ends with an error."""
    async with unit_of_work:
        msg = "boom"
        raise ValueError(msg)


@pytest.mark.anyio
async def test_session_is_not_available_outside_the_block() -> None:
    """There is no transaction before `async with` and after it, so asking for the session is a mistake."""
    unit_of_work, _ = make_unit_of_work()

    with pytest.raises(RuntimeError, match="only available inside"):
        _ = unit_of_work.session

    async with unit_of_work:
        pass

    with pytest.raises(RuntimeError, match="only available inside"):
        _ = unit_of_work.session


@pytest.mark.anyio
async def test_block_gives_the_session_and_closes_it() -> None:
    """The block works with one session and always closes it, which frees the connection."""
    unit_of_work, session = make_unit_of_work()

    async with unit_of_work as started:
        assert started is unit_of_work, "`async with` must give the unit of work itself"
        assert unit_of_work.session is session, "the block must work with the session the factory made"
        session.close.assert_not_awaited()

    session.close.assert_awaited_once()


@pytest.mark.anyio
async def test_nothing_is_committed_unless_asked() -> None:
    """Leaving the block without `commit()` must not save anything: the decision belongs to the interactor."""
    unit_of_work, session = make_unit_of_work()

    async with unit_of_work:
        pass

    session.commit.assert_not_awaited()


@pytest.mark.anyio
async def test_commit_and_rollback_reach_the_session() -> None:
    """The unit of work only passes the decision on to the session of the running block."""
    unit_of_work, session = make_unit_of_work()

    async with unit_of_work:
        await unit_of_work.commit()
        await unit_of_work.rollback()

    session.commit.assert_awaited_once()
    session.rollback.assert_awaited_once()


@pytest.mark.anyio
async def test_an_error_inside_the_block_is_not_hidden_and_the_session_is_closed() -> None:
    """A failed operation is reported to the caller, and its changes are not kept."""
    unit_of_work, session = make_unit_of_work()

    with pytest.raises(ValueError, match="boom"):
        await fail_inside_the_block(unit_of_work)

    session.close.assert_awaited_once()
    session.commit.assert_not_awaited()


@pytest.mark.anyio
async def test_a_running_unit_of_work_cannot_be_started_again() -> None:
    """One block is one transaction: a second start would silently mix two operations."""
    unit_of_work, _ = make_unit_of_work()

    async with unit_of_work:
        with pytest.raises(RuntimeError, match="already running"):
            await unit_of_work.__aenter__()


@pytest.mark.anyio
async def test_a_finished_unit_of_work_can_run_again() -> None:
    """After the block ends the object is free; each run gets a session from the factory."""
    unit_of_work, session = make_unit_of_work()

    async with unit_of_work:
        pass
    async with unit_of_work:
        pass

    assert session.close.await_count == 2, "each run must close its own session"


def test_every_request_gets_its_own_unit_of_work() -> None:
    """Two requests never share a unit of work, so they never share a transaction."""
    app = FastAPI()
    app.state.database = Database(UNREACHABLE)
    received: list[SqlUnitOfWork] = []

    @app.get("/probe")
    async def probe(unit_of_work: UnitOfWorkDep) -> dict[str, bool]:
        received.append(unit_of_work)
        return {"ok": True}

    with TestClient(app) as client:
        client.get("/probe")
        client.get("/probe")

    assert len(received) == 2, "both requests must reach the endpoint"
    assert received[0] is not received[1], "each request must get a new unit of work"


def test_the_sql_unit_of_work_keeps_the_promise_of_the_description() -> None:
    """Code written for `UnitOfWork` accepts `SqlUnitOfWork`: it has everything the description asks for."""
    unit_of_work, _ = make_unit_of_work()

    description: UnitOfWork = unit_of_work  # mypy checks this line: the implementation must fit the description

    assert isinstance(description, UnitOfWork), "the implementation must have every method of the description"
