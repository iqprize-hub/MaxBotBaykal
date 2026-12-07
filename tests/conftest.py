from collections.abc import AsyncGenerator

import pytest_asyncio

from db import Database


@pytest_asyncio.fixture
async def db() -> AsyncGenerator[Database]:
    database = Database(":memory:", schema_path="schema.sql")
    await database.init_schema()

    try:
        yield database
    finally:
        await database.close()
