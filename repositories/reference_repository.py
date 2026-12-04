from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import ActivityKind, LegalForm, ProjectStage, Region
from dto import RefItemDTO


class ReferenceRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get_regions(self) -> list[RefItemDTO]:
        async with self._session_factory() as session:
            result = await session.execute(select(Region).order_by(Region.region_name))
            return [
                RefItemDTO(id=item.region_id, name=item.region_name) for item in result.scalars()
            ]

    async def get_legal_forms(self) -> list[RefItemDTO]:
        async with self._session_factory() as session:
            result = await session.execute(select(LegalForm).order_by(LegalForm.form_name))
            return [RefItemDTO(id=item.form_id, name=item.form_name) for item in result.scalars()]

    async def get_activity_kinds(self) -> list[RefItemDTO]:
        async with self._session_factory() as session:
            result = await session.execute(select(ActivityKind).order_by(ActivityKind.type_name))
            return [RefItemDTO(id=item.type_id, name=item.type_name) for item in result.scalars()]

    async def get_stages(self) -> list[RefItemDTO]:
        async with self._session_factory() as session:
            result = await session.execute(select(ProjectStage).order_by(ProjectStage.stage_name))
            return [RefItemDTO(id=item.stage_id, name=item.stage_name) for item in result.scalars()]
