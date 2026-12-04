from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import AdminInfo


class AdminRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get_all_ids(self) -> set[int]:
        async with self._session_factory() as session:
            result = await session.execute(select(AdminInfo.user_id))
            return set(result.scalars().all())

    async def add(self, user_id: int) -> None:
        async with self._session_factory() as session:
            statement = insert(AdminInfo).values(user_id=user_id).on_conflict_do_nothing()
            await session.execute(statement)
            await session.commit()

    async def remove(self, user_id: int) -> None:
        async with self._session_factory() as session:
            statement = delete(AdminInfo).where(AdminInfo.user_id == user_id)
            await session.execute(statement)
            await session.commit()
