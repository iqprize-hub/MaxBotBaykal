from dto import ModerationStatus, ProjectCreateDTO, ProjectDTO


class ProjectsRepository:
    async def create_project(self, project_create_dto: ProjectCreateDTO) -> int:
        pass
    async def get_project(self, project_id) -> ProjectDTO | None:
        pass
    async def get_projects_by_status(self, status: ModerationStatus,
                                     limit: int, offset: int) -> tuple[list[ProjectDTO], int]:
        pass
    async def set_status(self, project_id: int, status: ModerationStatus, admin_id: int) -> None:
        pass
    async def delete(self, project_id: int) -> None:
        pass
    async def project_exists_by_id(self, project_id: int) -> bool:
        pass
