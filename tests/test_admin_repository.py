import pytest

from db import Database
from repositories import AdminRepository


@pytest.mark.asyncio
async def test_admin_add_get_and_remove(db: Database) -> None:
    repository = AdminRepository(db.session_factory)

    assert await repository.get_all_ids() == set()

    await repository.add(100)
    await repository.add(200)
    await repository.add(100)

    assert await repository.get_all_ids() == {100, 200}

    await repository.remove(100)
    await repository.remove(100)

    assert await repository.get_all_ids() == {200}

    await repository.remove(200)

    assert await repository.get_all_ids() == set()
