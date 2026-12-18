from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import (
    ActivityKind,
    LegalForm,
    Project,
    ProjectPhoto,
    ProjectStage,
    Region,
)
from dto import ModerationStatus, ProjectCreateDTO, ProjectDTO, ProjectUpdateDTO


class ProjectRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def create_project(self, project_create_dto: ProjectCreateDTO) -> int:
        async with self._session_factory() as session:
            project = Project(
                author_id=project_create_dto.author_user_id,
                project_name=project_create_dto.title,
                description=project_create_dto.description,
                project_link=project_create_dto.url,
                region_id=project_create_dto.region_id,
                form_id=project_create_dto.legal_form_id,
                stage_id=project_create_dto.stage_id,
                activity_kind_id=project_create_dto.activity_kind_id,
            )
            session.add(project)
            await session.flush()

            project_id = project.project_id

            photos = [
                ProjectPhoto(
                    project_id=project_id,
                    token=token,
                    position=position,
                )
                for position, token in enumerate(project_create_dto.photo_tokens)
            ]
            session.add_all(photos)

            await session.commit()
            return project_id

    async def get_project(self, project_id: int) -> ProjectDTO | None:
        async with self._session_factory() as session:
            result = await session.execute(
                self._select_with_references().where(Project.project_id == project_id)
            )
            row = result.one_or_none()

            if row is None:
                return None

            photos_result = await session.execute(
                select(ProjectPhoto)
                .where(ProjectPhoto.project_id == project_id)
                .order_by(
                    ProjectPhoto.position,
                    ProjectPhoto.photo_id,
                )
            )
            photo_tokens = [photo.token for photo in photos_result.scalars().all()]

            project, region, legal_form, activity_kind, stage = row 
            return self._to_project_dto(
                project,
                region,
                legal_form,
                activity_kind,
                stage,
                photo_tokens,
            )

    async def get_projects_by_status(
        self,
        status: ModerationStatus,
        limit: int,
        offset: int,
    ) -> tuple[list[ProjectDTO], int]:
        async with self._session_factory() as session:
            condition = Project.status == status.value

            total = await session.scalar(select(func.count(Project.project_id)).where(condition))

            result = await session.execute(
                self._select_with_references()
                .where(condition)
                .order_by(
                    Project.created_at.desc(),
                    Project.project_id.desc(),
                )
                .limit(limit)
                .offset(offset)
            )
            rows = result.all()

            if not rows:
                return [], int(total or 0)

            project_ids = [row[0].project_id for row in rows]

            photos_result = await session.execute(
                select(ProjectPhoto)
                .where(ProjectPhoto.project_id.in_(project_ids))
                .order_by(
                    ProjectPhoto.project_id,
                    ProjectPhoto.position,
                    ProjectPhoto.photo_id,
                )
            )

        photo_tokens = {project_id: [] for project_id in project_ids}
        for photo in photos_result.scalars().all():
            photo_tokens[photo.project_id].append(photo.token)

        items = [ 
            self._to_project_dto(
                project,
                region,
                legal_form,
                activity_kind,
                stage,
                photo_tokens[project.project_id],
            )
            for project, region, legal_form, activity_kind, stage in rows
        ]
        return items, int(total or 0)

    async def set_status(
        self,
        project_id: int,
        status: ModerationStatus,
        admin_id: int,
    ) -> None:
        async with self._session_factory() as session:
            statement = (
                update(Project)
                .where(Project.project_id == project_id)
                .values(
                    status=status.value,
                    reviewed_by=admin_id,
                    reviewed_at=func.now(),
                )
            )
            await session.execute(statement)
            await session.commit()

    async def update_project(self, data: ProjectUpdateDTO) -> None:
        """Меняет только переданные поля; фото заменяются целиком. Статус не затрагивается."""
        async with self._session_factory() as session:
            project = await session.get(Project, data.id)
            if project is None:
                return

            if data.title is not None:
                project.project_name = data.title
            if data.description is not None:
                project.description = data.description
            if data.url is not None:
                project.project_link = data.url.strip() or None
            if data.region_id is not None:
                project.region_id = data.region_id
            if data.legal_form_id is not None:
                project.form_id = data.legal_form_id
            if data.activity_kind_id is not None:
                project.activity_kind_id = data.activity_kind_id
            if data.stage_id is not None:
                project.stage_id = data.stage_id

            if data.photo_tokens is not None:
                await session.execute(
                    delete(ProjectPhoto).where(ProjectPhoto.project_id == data.id)
                )
                session.add_all(
                    ProjectPhoto(project_id=data.id, token=token, position=position)
                    for position, token in enumerate(data.photo_tokens)
                )

            await session.commit()

    async def delete(self, project_id: int) -> None:
        async with self._session_factory() as session:
            project = await session.get(Project, project_id)
            if project is None:
                return

            await session.delete(project)
            await session.commit()

    async def project_exists_by_id(self, project_id: int) -> bool:
        async with self._session_factory() as session:
            existing_id = await session.scalar(
                select(Project.project_id).where(Project.project_id == project_id).limit(1)
            )
            return existing_id is not None

    @staticmethod
    def _select_with_references():
        return (
            select(
                Project,
                Region.region_name,
                LegalForm.form_name,
                ActivityKind.type_name,
                ProjectStage.stage_name,
            )
            .join(Region, Project.region_id == Region.region_id)
            .join(LegalForm, Project.form_id == LegalForm.form_id)
            .join(ActivityKind, Project.activity_kind_id == ActivityKind.type_id)
            .join(ProjectStage, Project.stage_id == ProjectStage.stage_id)
        )

    @staticmethod
    def _to_project_dto(
        project: Project,
        region: str,
        legal_form: str,
        activity_kind: str,
        stage: str,
        photo_tokens: list[str],
    ) -> ProjectDTO:
        return ProjectDTO(
            id=project.project_id,
            author_user_id=project.author_id,
            title=project.project_name,
            description=project.description,
            url=project.project_link,
            region=region,
            legal_form=legal_form,
            activity_kind=activity_kind,
            stage=stage,
            photo_tokens=photo_tokens,
            moderation_status=ModerationStatus(project.status),
            created_at=project.created_at,
        )
