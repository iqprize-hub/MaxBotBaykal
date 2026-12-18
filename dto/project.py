from datetime import datetime

from pydantic import BaseModel, Field

from dto.common import TEXT_MAX, TITLE_MAX, URL_MAX, ModerationStatus, ReadDTO


# --- Проекты (предложенные, одобренные, отклонённые) ---
class ProjectCreateDTO(BaseModel):
    """Анкета «поделиться проектом»."""
    author_user_id: int
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    description: str = Field(min_length=1, max_length=TEXT_MAX)
    url: str | None = Field(default=None, max_length=URL_MAX)
    region_id: int
    legal_form_id: int
    activity_kind_id: int
    stage_id: int
    photo_tokens: list[str] = Field(default_factory=list, max_length=10)


class ProjectUpdateDTO(BaseModel):
    """Частичное изменение проекта. Что не передано (None), то не меняется."""
    id: int
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)
    description: str | None = Field(default=None, min_length=1, max_length=TEXT_MAX)
    # Пустая строка убирает ссылку.
    url: str | None = Field(default=None, max_length=URL_MAX)
    region_id: int | None = None
    legal_form_id: int | None = None
    activity_kind_id: int | None = None
    stage_id: int | None = None
    # Пустой список убирает все фото, None оставляет как есть.
    photo_tokens: list[str] | None = Field(default=None, max_length=10)


class ProjectDTO(ReadDTO):
    id: int
    author_user_id: int
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    description: str = Field(min_length=1, max_length=TEXT_MAX)
    url: str | None = Field(default=None, max_length=URL_MAX)
    region: str                 # названия из справочников, для показа
    legal_form: str
    activity_kind: str
    stage: str
    photo_tokens: list[str] = Field(default_factory=list, max_length=10)
    moderation_status: ModerationStatus
    created_at: datetime
