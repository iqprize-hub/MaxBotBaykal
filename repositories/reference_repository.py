from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import ActivityKind, LegalForm, ProjectStage, Region
from dto import RefItemDTO


class ReferenceRepository:
    """Репозиторий для чтения справочников.

    Инкапсулирует доступ к таблицам-справочникам: регионы,
    организационно-правовые формы, виды деятельности и стадии проекта.
    Наружу отдаёт DTO, а не ORM-модели. Для каждой операции открывается
    отдельная короткая сессия.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Создать репозиторий.

        Args:
            session_factory: Фабрика асинхронных сессий SQLAlchemy.
        """
        self._session_factory = session_factory

    async def get_regions(self) -> list[RefItemDTO]:
        """Получить список всех регионов.

        Returns:
            Список DTO регионов, отсортированный по названию
            в алфавитном порядке.
        """
        async with self._session_factory() as session:
            result = await session.execute(select(Region).order_by(Region.region_name))
            return [
                RefItemDTO(id=item.region_id, name=item.region_name) for item in result.scalars()
            ]

    async def get_legal_forms(self) -> list[RefItemDTO]:
        """Получить список всех организационно-правовых форм.

        Returns:
            Список DTO организационно-правовых форм, отсортированный
            по названию в алфавитном порядке.
        """
        async with self._session_factory() as session:
            result = await session.execute(select(LegalForm).order_by(LegalForm.form_name))
            return [RefItemDTO(id=item.form_id, name=item.form_name) for item in result.scalars()]

    async def get_activity_kinds(self) -> list[RefItemDTO]:
        """Получить список всех видов деятельности.

        Returns:
            Список DTO видов деятельности, отсортированный по названию
            в алфавитном порядке.
        """
        async with self._session_factory() as session:
            result = await session.execute(select(ActivityKind).order_by(ActivityKind.type_name))
            return [RefItemDTO(id=item.type_id, name=item.type_name) for item in result.scalars()]

    async def get_stages(self) -> list[RefItemDTO]:
        """Получить список всех стадий проекта.

        Returns:
            Список DTO стадий проекта, отсортированный по названию
            в алфавитном порядке.
        """
        async with self._session_factory() as session:
            result = await session.execute(select(ProjectStage).order_by(ProjectStage.stage_name))
            return [RefItemDTO(id=item.stage_id, name=item.stage_name) for item in result.scalars()]
