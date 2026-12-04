import pytest

from db import Database
from db.models import ActivityKind, LegalForm, ProjectStage, Region
from dto import RefItemDTO
from repositories import ReferenceRepository


@pytest.mark.asyncio
async def test_empty_references(db: Database) -> None:
    repository = ReferenceRepository(db.session_factory)

    assert await repository.get_regions() == []
    assert await repository.get_legal_forms() == []
    assert await repository.get_activity_kinds() == []
    assert await repository.get_stages() == []


@pytest.mark.asyncio
async def test_references_return_dto(db: Database) -> None:
    async with db.session_factory() as session:
        session.add_all(
            [
                Region(region_name="Республика Бурятия"),
                LegalForm(form_name="НКО"),
                ActivityKind(type_name="Экология"),
                ProjectStage(stage_name="Идея"),
            ]
        )
        await session.commit()

    repository = ReferenceRepository(db.session_factory)

    assert await repository.get_regions() == [RefItemDTO(id=1, name="Республика Бурятия")]
    assert await repository.get_legal_forms() == [RefItemDTO(id=1, name="НКО")]
    assert await repository.get_activity_kinds() == [RefItemDTO(id=1, name="Экология")]
    assert await repository.get_stages() == [RefItemDTO(id=1, name="Идея")]
