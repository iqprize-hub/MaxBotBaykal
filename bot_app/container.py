"""Сборка сервисов поверх бизнес-БД (БД №2)."""

from sqlalchemy import func, select

from db import Database
from db.models import (
    ActivityKind,
    DetailedInfoHeader,
    InfoHeaderBlock,
    LegalForm,
    MenuSection,
    ProjectStage,
    Region,
)
from dto import MenuKind
from exceptions import AdminsNotFoundError
from repositories import (
    AdminRepository,
    ProjectRepository,
    QuestionRepository,
    ReferenceRepository,
    SectionRepository,
)
from services import AdminService, MenuService, ProjectService, QuestionService, ReferenceService

from .config import ConfigError
from .domain import PAGE_SIZE, Services


async def build_services(database: Database, admin_ids: frozenset[int] = frozenset()) -> Services:
    """Создаёт репозитории и сервисы на общей фабрике сессий бизнес-БД.

    admin_ids — администраторы из настроек: добавляются в БД (повторно — без эффекта),
    чтобы при первом запуске AdminService не остался без единого админа.
    """
    session_factory = database.session_factory

    admin_repository = AdminRepository(session_factory)
    for user_id in admin_ids:
        await admin_repository.add(user_id)
    try:
        admin = await AdminService.create(admin_repository)
    except AdminsNotFoundError as exc:
        raise ConfigError(
            "В бизнес-БД нет ни одного администратора. Укажите id в переменной ADMIN_IDS."
        ) from exc

    references = ReferenceService(ReferenceRepository(session_factory))
    return Services(
        admin=admin,
        menu=MenuService(admin, SectionRepository(session_factory), PAGE_SIZE),
        projects=ProjectService(admin, references, ProjectRepository(session_factory), PAGE_SIZE),
        questions=QuestionService(admin, QuestionRepository(session_factory), PAGE_SIZE),
        references=references,
    )


async def seed_demo(database: Database) -> None:
    """Заполняет пустые таблицы демонстрационными данными (--seed-demo).

    Идемпотентно: таблица, в которой уже есть строки, не трогается.
    """
    async with database.session_factory() as session:

        async def is_empty(model) -> bool:
            return not await session.scalar(select(func.count()).select_from(model))

        if await is_empty(MenuSection):
            session.add_all(
                MenuSection(name=name, kind=kind.value)
                for name, kind in [
                    ("О проекте", MenuKind.CONTENT),
                    ("Лучшие практики", MenuKind.BEST_PRACTICES),
                    ("Возможности в моём регионе", MenuKind.MY_REGION),
                    ("Задать вопрос", MenuKind.ASK_QUESTION),
                ]
            )
            await session.flush()
            first = await session.scalar(
                select(MenuSection.section_id).order_by(MenuSection.section_id).limit(1)
            )
            block = InfoHeaderBlock(header="Что здесь можно сделать", section_id=first, position=0)
            session.add(block)
            await session.flush()
            session.add(
                DetailedInfoHeader(
                    block_id=block.block_id,
                    answer="Это демонстрационное наполнение. Здесь будут материалы команды.",
                )
            )
        if await is_empty(Region):
            session.add(Region(region_name="Забайкальский край"))
        if await is_empty(LegalForm):
            session.add_all(LegalForm(form_name=n) for n in ("НКО", "Инициативная группа"))
        if await is_empty(ActivityKind):
            session.add_all(ActivityKind(type_name=n) for n in ("Экология", "Образование"))
        if await is_empty(ProjectStage):
            session.add_all(ProjectStage(stage_name=n) for n in ("Идея", "Реализуется"))
        await session.commit()
