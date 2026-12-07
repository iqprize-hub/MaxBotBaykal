import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from db import Database
from db.models import (
    ActivityKind,
    LegalForm,
    Project,
    ProjectPhoto,
    ProjectStage,
    Region,
)
from dto import ModerationStatus, ProjectCreateDTO
from repositories import ProjectRepository


@pytest_asyncio.fixture
async def project_db(db: Database) -> Database:
    async with db.session_factory() as session:
        session.add_all(
            [
                Region(region_id=1, region_name="Бурятия"),
                LegalForm(form_id=1, form_name="НКО"),
                ActivityKind(type_id=1, type_name="Экология"),
                ProjectStage(stage_id=1, stage_name="Идея"),
            ]
        )
        await session.commit()

    return db


async def _create_project(
    repository: ProjectRepository,
    title: str,
    region_id: int = 1,
    photo_tokens: list[str] | None = None,
) -> int:
    return await repository.create_project(
        ProjectCreateDTO(
            author_user_id=100,
            title=title,
            description="Описание проекта",
            region_id=region_id,
            legal_form_id=1,
            activity_kind_id=1,
            stage_id=1,
            photo_tokens=photo_tokens or [],
        )
    )


@pytest.mark.asyncio
async def test_create_and_get_project(project_db: Database) -> None:
    repository = ProjectRepository(project_db.session_factory)

    project_id = await repository.create_project(
        ProjectCreateDTO(
            author_user_id=100,
            title="Экологический проект",
            description="Описание проекта",
            url="https://example.com/project",
            region_id=1,
            legal_form_id=1,
            activity_kind_id=1,
            stage_id=1,
            photo_tokens=["photo-2", "photo-1"],
        )
    )

    assert await repository.project_exists_by_id(project_id)

    project = await repository.get_project(project_id)

    assert project is not None
    assert project.id == project_id
    assert project.author_user_id == 100
    assert project.title == "Экологический проект"
    assert project.description == "Описание проекта"
    assert project.url == "https://example.com/project"
    assert project.region == "Бурятия"
    assert project.legal_form == "НКО"
    assert project.activity_kind == "Экология"
    assert project.stage == "Идея"
    assert project.photo_tokens == ["photo-2", "photo-1"]
    assert project.moderation_status == ModerationStatus.PENDING


@pytest.mark.asyncio
async def test_missing_project(project_db: Database) -> None:
    repository = ProjectRepository(project_db.session_factory)

    assert await repository.get_project(999) is None
    assert not await repository.project_exists_by_id(999)


@pytest.mark.asyncio
async def test_projects_status_pagination(project_db: Database) -> None:
    repository = ProjectRepository(project_db.session_factory)

    first_id = await _create_project(repository, "Первый проект")
    second_id = await _create_project(repository, "Второй проект")
    third_id = await _create_project(repository, "Третий проект")

    first_page, total = await repository.get_projects_by_status(
        ModerationStatus.PENDING,
        limit=2,
        offset=0,
    )

    assert total == 3
    assert [project.id for project in first_page] == [third_id, second_id]

    second_page, total = await repository.get_projects_by_status(
        ModerationStatus.PENDING,
        limit=2,
        offset=2,
    )

    assert total == 3
    assert [project.id for project in second_page] == [first_id]

    approved, approved_total = await repository.get_projects_by_status(
        ModerationStatus.APPROVED,
        limit=10,
        offset=0,
    )

    assert approved == []
    assert approved_total == 0


@pytest.mark.asyncio
async def test_set_project_status(project_db: Database) -> None:
    repository = ProjectRepository(project_db.session_factory)
    project_id = await _create_project(repository, "Проект для модерации")

    await repository.set_status(
        project_id,
        ModerationStatus.APPROVED,
        admin_id=777,
    )

    project = await repository.get_project(project_id)

    assert project is not None
    assert project.moderation_status == ModerationStatus.APPROVED

    async with project_db.session_factory() as session:
        stored_project = await session.get(Project, project_id)

        assert stored_project is not None
        assert stored_project.reviewed_by == 777
        assert stored_project.reviewed_at is not None


@pytest.mark.asyncio
async def test_delete_project_cascades_photos(project_db: Database) -> None:
    repository = ProjectRepository(project_db.session_factory)
    project_id = await _create_project(
        repository,
        "Проект с фотографиями",
        photo_tokens=["photo-1", "photo-2"],
    )

    await repository.delete(project_id)

    assert await repository.get_project(project_id) is None
    assert not await repository.project_exists_by_id(project_id)

    async with project_db.session_factory() as session:
        result = await session.execute(
            select(ProjectPhoto).where(ProjectPhoto.project_id == project_id)
        )
        assert result.scalars().all() == []


@pytest.mark.asyncio
async def test_invalid_reference_rolls_back(project_db: Database) -> None:
    repository = ProjectRepository(project_db.session_factory)

    with pytest.raises(IntegrityError):
        await _create_project(
            repository,
            "Проект с несуществующим регионом",
            region_id=999,
        )

    projects, total = await repository.get_projects_by_status(
        ModerationStatus.PENDING,
        limit=10,
        offset=0,
    )

    assert projects == []
    assert total == 0
