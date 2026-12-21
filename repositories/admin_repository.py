from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import AdminInfo


class AdminRepository:
    """Репозиторий для работы с администраторами бота.

    Инкапсулирует доступ к таблице ``admin_info``. Для каждой операции
    открывается отдельная короткая сессия.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Создать репозиторий.

        Args:
            session_factory: Фабрика асинхронных сессий SQLAlchemy,
                с помощью которой выполняются все запросы к БД.
        """
        self._session_factory = session_factory

    async def get_all_ids(self) -> set[int]:
        """Получить идентификаторы всех администраторов.

        Returns:
            Множество идентификаторов пользователей-администраторов.
            Если администраторов нет, возвращается пустое множество.
        """
        async with self._session_factory() as session:
            result = await session.execute(select(AdminInfo.user_id))
            # Множество удобно для быстрой проверки вида `user_id in admins`.
            return set(result.scalars().all())

    async def add(self, user_id: int) -> None:
        """Добавить администратора.

        Args:
            user_id: Идентификатор пользователя в мессенджере.
        """
        async with self._session_factory() as session:
            statement = insert(AdminInfo).values(user_id=user_id).on_conflict_do_nothing()
            await session.execute(statement)
            await session.commit()

    async def remove(self, user_id: int) -> None:
        """Удалить администратора.

        Args:
            user_id: Идентификатор пользователя в мессенджере.
        """
        async with self._session_factory() as session:
            statement = delete(AdminInfo).where(AdminInfo.user_id == user_id)
            await session.execute(statement)
            await session.commit()
