"""Wiring contract for the team's completed repositories, not a working factory yet."""

from repositories import AdminRepository, ReferenceRepository
from services import AdminService, MenuService, ProjectService, QuestionService, ReferenceService

from .domain import Services


async def build_services():
    # Do not silently run the pass-only repositories supplied in the original ZIP.
    raise RuntimeError(
        "Implement and inject SectionRepository, ProjectRepository and QuestionRepository first. See BOT_HANDOFF.md."  # noqa: E501
    )


async def wire_completed_repositories(database, sections, projects, questions):
    """Database lifetime/close belongs to the calling application factory."""
    admin = await AdminService.create(AdminRepository(database.session_factory))
    refs = ReferenceService(ReferenceRepository(database.session_factory))
    return Services(
        admin,
        MenuService(admin, sections, 8),
        ProjectService(admin, refs, projects, 8),
        QuestionService(admin, questions, 8),
        refs,
    )
