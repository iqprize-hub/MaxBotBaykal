from dto import ModerationStatus, Page, ProjectCreateDTO, ProjectDTO, ProjectUpdateDTO, RefKind
from exceptions import (
    AdminAuthorizationFailedError,
    InvalidArgumentError,
    InvalidBlockError,
    ProjectNotFoundError,
)
from repositories import ProjectRepository
from .admin_service import AdminService
from .reference_service import ReferenceService


class ProjectService:
    def __init__(self, admin_service: AdminService, reference_service: ReferenceService,
                 repository: ProjectRepository, page_size: int):
        if page_size <= 0:
            raise InvalidArgumentError("Некорректный размер страницы")
        self._admin_service = admin_service
        self._repository = repository
        self._reference_service = reference_service
        self._page_size = page_size

    async def submit(self, data: ProjectCreateDTO) -> int:
        await self._ensure_references(
            region_id=data.region_id,
            legal_form_id=data.legal_form_id,
            activity_kind_id=data.activity_kind_id,
            stage_id=data.stage_id,
        )
        return await self._repository.create_project(data)

    async def get(self, project_id: int) -> ProjectDTO:
        project = await self._repository.get_project(project_id)
        if project is None:
            raise ProjectNotFoundError("Не существует проекта с переданным id")
        return project

    async def approved_projects(self, page: int = 0) -> Page[ProjectDTO]:
        ProjectService._validate_page(page)
        items, total = await self._repository.get_projects_by_status(ModerationStatus.APPROVED,
                                                            self._page_size, page * self._page_size)
        ProjectService._blocks_validate(items, total, page)
        return Page(items=items, total=total, page=page, page_size=self._page_size)

    # Методы администраторов
    async def pending_projects(self, admin_id: int, page: int = 0) -> Page[ProjectDTO]:
        await self._ensure_admin(admin_id)
        ProjectService._validate_page(page)
        items, total = await self._repository.get_projects_by_status(ModerationStatus.PENDING,
                                                            self._page_size, page * self._page_size)
        ProjectService._blocks_validate(items, total, page)
        return Page(items=items, total=total, page=page, page_size=self._page_size)

    async def approve(self, admin_id: int, project_id: int) -> None:
        await self._ensure_admin(admin_id)
        await self._ensure_project(project_id)
        await self._repository.set_status(project_id, ModerationStatus.APPROVED, admin_id)

    async def reject(self, admin_id: int, project_id: int) -> None:
        await self._ensure_admin(admin_id)
        await self._ensure_project(project_id)
        await self._repository.set_status(project_id, ModerationStatus.REJECTED, admin_id)

    async def update_project(self, admin_id: int, data: ProjectUpdateDTO) -> None:
        """Изменить проект (например, уже одобренный). Модерационный статус не меняется."""
        await self._ensure_admin(admin_id)
        await self._ensure_project(data.id)
        await self._ensure_references(
            region_id=data.region_id,
            legal_form_id=data.legal_form_id,
            activity_kind_id=data.activity_kind_id,
            stage_id=data.stage_id,
        )
        await self._repository.update_project(data)

    async def delete(self, admin_id: int, project_id: int) -> None:
        await self._ensure_admin(admin_id)
        await self._ensure_project(project_id)
        await self._repository.delete(project_id)

    # Вспомогательные методы
    @staticmethod
    def _blocks_validate(items: list[ProjectDTO], total: int, page: int) -> None:
        if total > 0 and not items:
            if page == 0:
                raise InvalidBlockError("Страница пустая")
            raise InvalidArgumentError("Некорректный номер страницы")

    @staticmethod
    def _validate_page(page: int):
        if page < 0:
            raise InvalidArgumentError("Некорректный номер страницы")

    async def _ensure_references(
        self,
        region_id: int | None,
        legal_form_id: int | None,
        activity_kind_id: int | None,
        stage_id: int | None,
    ) -> None:
        """Все переданные (не None) id должны существовать в справочниках."""
        checks = [
            (RefKind.REGION, region_id),
            (RefKind.LEGAL_FORM, legal_form_id),
            (RefKind.ACTIVITY_KIND, activity_kind_id),
            (RefKind.STAGE, stage_id),
        ]
        for kind, ref_id in checks:
            if ref_id is None:
                continue
            if not await self._reference_service.item_exists_by_id(ref_id, kind):
                raise InvalidArgumentError(f"Передан некорректный id {kind.value}")

    async def _ensure_admin(self, admin_id: int) -> None:
        if not self._admin_service.is_admin(admin_id):
            raise AdminAuthorizationFailedError("Пользователь - не админ")

    async def _ensure_project(self, project_id: int) -> None:
        if not await self._repository.project_exists_by_id(project_id):
            raise ProjectNotFoundError("Не существует проекта с переданным id")
