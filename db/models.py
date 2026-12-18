from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Text, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Region(Base):
    __tablename__ = "regions"

    region_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    region_name: Mapped[str] = mapped_column(Text, unique=True)


class LegalForm(Base):
    __tablename__ = "legal_forms"

    form_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    form_name: Mapped[str] = mapped_column(Text, unique=True)


class ActivityKind(Base):
    __tablename__ = "types_of_activity"

    type_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    type_name: Mapped[str] = mapped_column(Text, unique=True)


class ProjectStage(Base):
    __tablename__ = "project_stages"

    stage_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    stage_name: Mapped[str] = mapped_column(Text, unique=True)


class AdminInfo(Base):
    __tablename__ = "admin_info"

    user_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    added_at: Mapped[datetime] = mapped_column(
        DateTime(),
        server_default=func.now(),
    )


class MenuSection(Base):
    __tablename__ = "menu_sections"

    section_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    # Текст экрана раздела; None — показывается стандартная подпись.
    description: Mapped[str | None] = mapped_column(Text)


class InfoHeaderBlock(Base):
    __tablename__ = "info_header_blocks"

    block_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    header: Mapped[str] = mapped_column(Text)
    section_id: Mapped[int] = mapped_column(
        ForeignKey("menu_sections.section_id", ondelete="CASCADE"),
    )
    # None — блок лежит прямо в разделе меню; иначе он вложен в другой блок.
    parent_block_id: Mapped[int | None] = mapped_column(
        ForeignKey("info_header_blocks.block_id", ondelete="CASCADE"),
    )
    position: Mapped[int] = mapped_column(server_default="0")
    region_id: Mapped[int | None] = mapped_column(
        ForeignKey("regions.region_id", ondelete="RESTRICT"),
    )


class DetailedInfoHeader(Base):
    __tablename__ = "detailed_info_header"

    header_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    block_id: Mapped[int] = mapped_column(
        ForeignKey("info_header_blocks.block_id", ondelete="CASCADE"),
        unique=True,
    )
    answer: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(Text)


class BlockPhoto(Base):
    __tablename__ = "block_photo"

    photo_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    block_id: Mapped[int] = mapped_column(
        ForeignKey("info_header_blocks.block_id", ondelete="CASCADE"),
    )
    token: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(server_default="0")


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (CheckConstraint("status IN ('pending', 'approved', 'rejected')"),)

    project_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    author_id: Mapped[int]
    project_name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    project_link: Mapped[str | None] = mapped_column(Text)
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
    status: Mapped[str] = mapped_column(Text, server_default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(),
        server_default=func.now(),
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime())
    reviewed_by: Mapped[int | None]


class ProjectPhoto(Base):
    __tablename__ = "project_photo"

    photo_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.project_id", ondelete="CASCADE"),
    )
    token: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(server_default="0")


class UserQuestion(Base):
    __tablename__ = "user_questions"
    __table_args__ = (CheckConstraint("is_answered IN (0, 1)"),)

    question_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int]
    topic: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    is_answered: Mapped[bool] = mapped_column(server_default="0")
    answer: Mapped[str | None] = mapped_column(Text)
    answered_by: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(),
        server_default=func.now(),
    )
    answered_at: Mapped[datetime | None] = mapped_column(DateTime())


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
