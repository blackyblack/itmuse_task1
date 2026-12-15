from pathlib import Path

from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

Connection = AsyncConnection[DictRow]
Pool = AsyncConnectionPool[Connection]


def create_pool(dsn: str) -> Pool:
    return AsyncConnectionPool(
        dsn,
        kwargs={"row_factory": dict_row},
        min_size=1,
        max_size=8,
        open=False,
    )


async def ensure_schema(pool: Pool) -> None:
    schema = (Path(__file__).parent / "schema" / "schema.sql").read_text(encoding="utf-8")
    async with pool.connection() as conn:
        await conn.execute(schema)
