import asyncio
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
from psycopg import AsyncConnection
from testcontainers.community.postgres import PostgresContainer

from itmuse.database import Pool, create_pool, ensure_schema
from itmuse.main import app


def pytest_asyncio_loop_factories() -> dict[str, type[asyncio.AbstractEventLoop]]:
    # psycopg needs a selector loop on Windows.
    return {"selector": asyncio.SelectorEventLoop}


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    with PostgresContainer("postgres:17-alpine", dbname="testpartners", driver=None) as postgres:
        yield postgres.get_connection_url()


@pytest.fixture
async def pool(postgres_url: str) -> AsyncIterator[Pool]:
    async with await AsyncConnection.connect(
        postgres_url, dbname="postgres", autocommit=True
    ) as admin:
        await admin.execute("DROP DATABASE IF EXISTS testpartners")
        await admin.execute("CREATE DATABASE testpartners")

    async with create_pool(postgres_url) as pool:
        await ensure_schema(pool)
        yield pool


@pytest.fixture
async def api(pool: Pool, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    # Manually manage the worker
    monkeypatch.setattr(app.state, "pool", pool, raising=False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
