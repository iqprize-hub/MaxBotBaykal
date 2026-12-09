"""Демонстрационные сервисы и репозитории для локального запуска бота.

В этом режиме бизнес-данные хранятся в отдельном SQLite-хранилище Store.
SQLAlchemy-репозитории из пакета repositories здесь не используются:
они предназначены для настоящей БД команды и принимают async_sessionmaker,
а не объект Store.
"""

from datetime import datetime, timezone

from dto import (
    AnswerResult,
    BlockDetailDTO,
    BlockDTO,
    MenuKind,
    MenuSectionDTO,
    ModerationStatus,
    ProjectDTO,
    QuestionDTO,
    RefItemDTO,
)
from services import MenuService, ProjectService, QuestionService, ReferenceService

from .domain import Services


class DemoAdminService:
    """Минимальный список администраторов для демонстрационного режима."""

    def __init__(self, admin_ids: set[int]):
        self._admin_ids = set(admin_ids)
        if not self._admin_ids:
            raise ValueError("Для демонстрационного режима нужен хотя бы один администратор")

    def is_admin(self, user_id: int) -> bool:
        return user_id in self._admin_ids

    def ids(self) -> frozenset[int]:
        return frozenset(self._admin_ids)

    async def reload(self) -> None:
        """В демо-режиме список администраторов задаётся через DEMO_ADMIN_IDS."""


class DemoReferenceRepository:
    """Небольшие справочники, необходимые для демонстрации анкеты проекта."""

    async def get_regions(self) -> list[RefItemDTO]:
        return [RefItemDTO(id=1, name="Забайкальский край")]

    async def get_legal_forms(self) -> list[RefItemDTO]:
        return [
            RefItemDTO(id=1, name="НКО"),
            RefItemDTO(id=2, name="Инициативная группа"),
        ]

    async def get_activity_kinds(self) -> list[RefItemDTO]:
        return [
            RefItemDTO(id=1, name="Экология"),
            RefItemDTO(id=2, name="Образование"),
        ]

    async def get_stages(self) -> list[RefItemDTO]:
        return [
            RefItemDTO(id=1, name="Реализуется"),
            RefItemDTO(id=2, name="Идея"),
        ]


class DemoMenuRepository:
    async def get_main_menu(self) -> list[MenuSectionDTO]:
        return [
            MenuSectionDTO(id=section_id, title=title, kind=kind)
            for section_id, title, kind in [
                (1, "О проекте", MenuKind.CONTENT),
                (2, "Лучшие практики", MenuKind.BEST_PRACTICES),
                (3, "Возможности в моём регионе", MenuKind.MY_REGION),
                (4, "Задать вопрос", MenuKind.ASK_QUESTION),
            ]
        ]

    async def get_section(self, section_id: int) -> MenuSectionDTO | None:
        return next(
            (item for item in await self.get_main_menu() if item.id == section_id),
            None,
        )

    async def blocks(self, section_id: int, limit: int, offset: int):
        data = [BlockDTO(id=1, title="Что здесь можно сделать")] if section_id == 1 else []
        return data[offset : offset + limit], len(data)

    async def get_by_region_blocks(self, region_id: int, limit: int, offset: int):
        return await self.blocks(1 if region_id == 1 else 0, limit, offset)

    async def block_detail(self, block_id: int) -> BlockDetailDTO | None:
        if block_id != 1:
            return None
        return BlockDetailDTO(
            block_id=1,
            title="Что здесь можно сделать",
            body=(
                "Это демонстрационное наполнение. Здесь будут проверенные материалы "
                "команды о региональных проектах."
            ),
        )


class DemoProjectRepository:
    def __init__(self, store):
        self._store = store

    def records(self) -> list[dict]:
        return self._store.entities("project")

    async def create_project(self, dto) -> int:
        return self._store.put_entity(
            "project",
            {
                **dto.model_dump(mode="json"),
                "moderation_status": ModerationStatus.PENDING.value,
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
        )

    async def get_project(self, project_id: int) -> ProjectDTO | None:
        row = self._store.entity("project", project_id)
        if row is None:
            return None

        references = DemoReferenceRepository()
        lookup_methods = {
            "region": (references.get_regions, "region_id"),
            "legal_form": (references.get_legal_forms, "legal_form_id"),
            "activity_kind": (references.get_activity_kinds, "activity_kind_id"),
            "stage": (references.get_stages, "stage_id"),
        }
        names = {}
        for field, (method, id_field) in lookup_methods.items():
            values = await method()
            match = next((item for item in values if item.id == row[id_field]), None)
            if match is None:
                raise ValueError(f"В демо-справочнике отсутствует значение {id_field}={row[id_field]}")
            names[field] = match.name

        return ProjectDTO(**row, **names)

    async def get_projects_by_status(self, status, limit: int, offset: int):
        status_value = getattr(status, "value", status)
        rows = [row for row in self.records() if row["moderation_status"] == status_value]
        items = [
            project
            for row in rows[offset : offset + limit]
            if (project := await self.get_project(row["id"])) is not None
        ]
        return items, len(rows)

    async def set_status(self, project_id: int, status, admin_id: int) -> None:
        row = self._store.entity("project", project_id)
        if row is None:
            raise ValueError("Проект не найден")
        if row["moderation_status"] != ModerationStatus.PENDING.value:
            raise ValueError("Решение по проекту уже принято")
        row.update(
            moderation_status=getattr(status, "value", status),
            reviewed_by=admin_id,
        )
        self._store.put_entity("project", row, project_id)

    async def project_exists_by_id(self, project_id: int) -> bool:
        return self._store.entity("project", project_id) is not None

    async def delete(self, project_id: int) -> None:
        # В демонстрационном Store нет отдельного метода удаления сущности.
        with self._store.db:
            self._store.db.execute(
                "DELETE FROM reference_entities WHERE kind=? AND id=?",
                ("project", project_id),
            )


class DemoQuestionRepository:
    def __init__(self, store):
        self._store = store

    def records(self) -> list[dict]:
        return self._store.entities("question")

    async def create(self, dto) -> int:
        return self._store.put_entity(
            "question",
            {
                **dto.model_dump(mode="json"),
                "answered": False,
                "answer_text": None,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "answered_at": None,
            },
        )

    async def get_question(self, question_id: int) -> QuestionDTO | None:
        row = self._store.entity("question", question_id)
        return QuestionDTO(**row) if row else None

    async def get_unanswered(self, limit: int, offset: int):
        rows = [row for row in self.records() if not row["answered"]]
        items = [QuestionDTO(**row) for row in rows[offset : offset + limit]]
        return items, len(rows)

    async def answer(self, question_id: int, text: str, admin_id: int) -> AnswerResult:
        row = self._store.entity("question", question_id)
        if row is None:
            return AnswerResult.NOT_FOUND
        if row["answered"]:
            return AnswerResult.ALREADY_ANSWERED

        row.update(
            answered=True,
            answer_text=text,
            answered_by=admin_id,
            answered_at=datetime.now(timezone.utc).isoformat(),
        )
        self._store.put_entity("question", row, question_id)
        return AnswerResult.OK


def reference_services(store, admin_ids: set[int]) -> Services:
    """Собирает полностью автономные сервисы для запуска с флагом --demo.

    Важно: store здесь используется только демо-репозиториями проектов и вопросов.
    SQLAlchemy-репозитории из пакета repositories в этом режиме не создаются.
    """
    admin = DemoAdminService(admin_ids)
    reference_repository = DemoReferenceRepository()
    references = ReferenceService(reference_repository)

    project_repository = DemoProjectRepository(store)
    question_repository = DemoQuestionRepository(store)

    projects = ProjectService(admin, references, project_repository, 8)
    questions = QuestionService(admin, question_repository, 8)
    menu = MenuService(admin, DemoMenuRepository(), 8)

    return Services(
        admin=admin,
        menu=menu,
        projects=projects,
        questions=questions,
        references=references,
    )
