from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Text, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Базовый класс для всех ORM-моделей приложения.

    Хранит общий реестр метаданных (``Base.metadata``), в котором
    регистрируются таблицы всех унаследованных моделей.
    """

    pass


class Region(Base):
    """Справочник регионов.

    Attributes:
        region_id: Первичный ключ региона.
        region_name: Название региона (уникальное).
    """

    __tablename__ = "regions"

    region_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    region_name: Mapped[str] = mapped_column(Text, unique=True)


class LegalForm(Base):
    """Справочник организационно-правовых форм.

    Attributes:
        form_id: Первичный ключ формы.
        form_name: Название организационно-правовой формы (уникальное).
    """

    __tablename__ = "legal_forms"

    form_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    form_name: Mapped[str] = mapped_column(Text, unique=True)


class ActivityKind(Base):
    """Справочник видов деятельности.

    Attributes:
        type_id: Первичный ключ вида деятельности.
        type_name: Название вида деятельности (уникальное).
    """

    __tablename__ = "types_of_activity"

    type_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    type_name: Mapped[str] = mapped_column(Text, unique=True)


class ProjectStage(Base):
    """Справочник стадий проекта.

    Attributes:
        stage_id: Первичный ключ стадии.
        stage_name: Название стадии проекта (уникальное).
    """

    __tablename__ = "project_stages"

    stage_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    stage_name: Mapped[str] = mapped_column(Text, unique=True)


class AdminInfo(Base):
    """Администраторы бота.

    Attributes:
        user_id: Идентификатор пользователя в мессенджере. Задаётся
            извне, а не генерируется базой данных.
        added_at: Дата и время добавления администратора.
    """

    __tablename__ = "admin_info"

    user_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    # server_default: время проставляет сама БД в момент вставки записи.
    added_at: Mapped[datetime] = mapped_column(
        DateTime(),
        server_default=func.now(),
    )


class MenuSection(Base):
    """Раздел меню бота.

    Attributes:
        section_id: Первичный ключ раздела.
        name: Название раздела.
        kind: Тип раздела.
        description: Текст экрана раздела. ``None``, если описание не
            задано: тогда показывается стандартная подпись.
    """

    __tablename__ = "menu_sections"

    section_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    # Текст экрана раздела; None — показывается стандартная подпись.
    description: Mapped[str | None] = mapped_column(Text)


class InfoHeaderBlock(Base):
    """Информационный блок (заголовок) внутри раздела меню.

    Блоки образуют дерево: блок может быть вложен в другой блок.

    Attributes:
        block_id: Первичный ключ блока.
        header: Текст заголовка блока.
        section_id: Раздел меню, которому принадлежит блок. У вложенного
            блока совпадает с разделом родителя.
        parent_block_id: Родительский блок. ``None``, если блок лежит
            прямо в разделе меню.
        position: Порядковая позиция блока среди «соседей» (блоков с тем
            же родителем или, для корневых блоков, того же раздела).
        region_id: Регион, к которому относится блок. ``None``, если блок
            не привязан к конкретному региону.
    """

    __tablename__ = "info_header_blocks"

    block_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    header: Mapped[str] = mapped_column(Text)
    # CASCADE: при удалении раздела удаляются и все его блоки.
    section_id: Mapped[int] = mapped_column(
        ForeignKey("menu_sections.section_id", ondelete="CASCADE"),
    )
    # None — блок лежит прямо в разделе меню; иначе он вложен в другой блок.
    # Самоссылка: CASCADE удаляет вложенные блоки вместе с родителем.
    parent_block_id: Mapped[int | None] = mapped_column(
        ForeignKey("info_header_blocks.block_id", ondelete="CASCADE"),
    )
    position: Mapped[int] = mapped_column(server_default="0")
    # RESTRICT: регион нельзя удалить, пока на него ссылаются блоки.
    region_id: Mapped[int | None] = mapped_column(
        ForeignKey("regions.region_id", ondelete="RESTRICT"),
    )


class DetailedInfoHeader(Base):
    """Подробный ответ к информационному блоку.

    Связь с ``InfoHeaderBlock`` один к одному: у блока может быть
    не более одной подробной информации.

    Attributes:
        header_id: Первичный ключ записи.
        block_id: Блок, к которому относится подробный ответ.
        answer: Текст подробного ответа.
        source_url: Ссылка на источник информации (необязательна).
    """

    __tablename__ = "detailed_info_header"

    header_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # unique=True превращает связь «один ко многим» в «один к одному».
    # CASCADE: при удалении блока подробный ответ удаляется вместе с ним.
    block_id: Mapped[int] = mapped_column(
        ForeignKey("info_header_blocks.block_id", ondelete="CASCADE"),
        unique=True,
    )
    answer: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(Text)


class BlockPhoto(Base):
    """Фотография, прикреплённая к информационному блоку.

    Attributes:
        photo_id: Первичный ключ фотографии.
        block_id: Блок, к которому прикреплена фотография.
        token: Токен загруженного изображения.
        position: Порядковая позиция фотографии среди фото блока.
    """

    __tablename__ = "block_photo"

    photo_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # CASCADE: при удалении блока удаляются и его фотографии.
    block_id: Mapped[int] = mapped_column(
        ForeignKey("info_header_blocks.block_id", ondelete="CASCADE"),
    )
    token: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(server_default="0")


class Project(Base):
    """Проект, отправленный пользователем на модерацию.

    Допустимые значения ``status``: ``pending`` (на рассмотрении),
    ``approved`` (одобрен), ``rejected`` (отклонён).

    Attributes:
        project_id: Первичный ключ проекта.
        author_id: Идентификатор автора в мессенджере.
        project_name: Название проекта.
        description: Описание проекта.
        project_link: Ссылка на проект (необязательна).
        region_id: Регион проекта.
        form_id: Организационно-правовая форма.
        stage_id: Стадия проекта.
        activity_kind_id: Вид деятельности.
        status: Статус модерации. По умолчанию ``pending``.
        created_at: Дата и время создания заявки.
        reviewed_at: Дата и время рассмотрения. ``None``, если проект
            ещё не рассмотрен.
        reviewed_by: Идентификатор модератора, рассмотревшего проект.
            ``None``, если проект ещё не рассмотрен.
    """

    __tablename__ = "projects"
    # Ограничение на уровне БД: статус не может принимать
    # значения вне списка допустимых.
    __table_args__ = (CheckConstraint("status IN ('pending', 'approved', 'rejected')"),)

    project_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    author_id: Mapped[int]
    project_name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    project_link: Mapped[str | None] = mapped_column(Text)
    # RESTRICT для всех справочников ниже: нельзя удалить запись справочника,
    # пока на неё ссылается хотя бы один проект.
    region_id: Mapped[int] = mapped_column(
        ForeignKey("regions.region_id", ondelete="RESTRICT"),
    )
    form_id: Mapped[int] = mapped_column(
        ForeignKey("legal_forms.form_id", ondelete="RESTRICT"),
    )
    stage_id: Mapped[int] = mapped_column(
        ForeignKey("project_stages.stage_id", ondelete="RESTRICT"),
    )
    activity_kind_id: Mapped[int] = mapped_column(
        ForeignKey("types_of_activity.type_id", ondelete="RESTRICT"),
    )
    # Новые проекты попадают на модерацию со статусом "pending".
    status: Mapped[str] = mapped_column(Text, server_default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(),
        server_default=func.now(),
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime())
    reviewed_by: Mapped[int | None]


class ProjectPhoto(Base):
    """Фотография, прикреплённая к проекту.

    Attributes:
        photo_id: Первичный ключ фотографии.
        project_id: Проект, к которому прикреплена фотография.
        token: Токен загруженного изображения.
        position: Порядковая позиция фотографии среди фото проекта.
    """

    __tablename__ = "project_photo"

    photo_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # CASCADE: при удалении проекта удаляются и его фотографии.
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.project_id", ondelete="CASCADE"),
    )
    token: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(server_default="0")


class UserQuestion(Base):
    """Вопрос пользователя и ответ на него.

    Attributes:
        question_id: Первичный ключ вопроса.
        user_id: Идентификатор пользователя, задавшего вопрос.
        topic: Тема вопроса.
        text: Текст вопроса.
        phone: Контактный телефон (необязателен).
        email: Контактный адрес электронной почты (необязателен).
        is_answered: Признак того, что на вопрос уже ответили.
        answer: Текст ответа. ``None``, пока ответа нет.
        answered_by: Идентификатор отвечавшего. ``None``, пока ответа нет.
        created_at: Дата и время создания вопроса.
        answered_at: Дата и время ответа. ``None``, пока ответа нет.
    """

    __tablename__ = "user_questions"
    # В SQLite нет отдельного типа boolean, поэтому флаг хранится как 0/1,
    # а ограничение не даёт записать в него другое значение.
    __table_args__ = (CheckConstraint("is_answered IN (0, 1)"),)

    question_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int]
    topic: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    # По умолчанию вопрос считается неотвеченным (0).
    is_answered: Mapped[bool] = mapped_column(server_default="0")
    answer: Mapped[str | None] = mapped_column(Text)
    answered_by: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(),
        server_default=func.now(),
    )
    answered_at: Mapped[datetime | None] = mapped_column(DateTime())


# Публичный интерфейс модуля: список моделей, доступных при
# `from module import *` (в алфавитном порядке).
__all__ = [
    "ActivityKind",
    "AdminInfo",
    "Base",
    "BlockPhoto",
    "DetailedInfoHeader",
    "InfoHeaderBlock",
    "LegalForm",
    "MenuSection",
    "Project",
    "ProjectPhoto",
    "ProjectStage",
    "Region",
    "UserQuestion",
]
