from datetime import datetime
from enum import StrEnum
from typing import Generic, TypeVar
from pydantic import BaseModel, ConfigDict, Field, model_validator
T = TypeVar('T')

# Лимиты под ограничения сообщений MAX (текст сообщения до 4000 символов)
TITLE_MAX = 200
TEXT_MAX = 3500
URL_MAX = 500

class ReadDTO(BaseModel):
    """База для DTO чтения: неизменяемые, можно строить из ORM-объектов."""
    model_config = ConfigDict(frozen=True, from_attributes=True)

class ModerationStatus(StrEnum):
    PENDING = 'pending'      # на рассмотрении
    APPROVED = 'approved'    # одобрен (виден в «примерах успешных»)
    REJECTED = 'rejected'    # отклонён

class MenuKind(StrEnum):
    CONTENT = 'content'                  # обычный раздел с блоками
    BEST_PRACTICES = 'best_practices'    # «Лучшие практики» (системный)
    MY_REGION = 'my_region'              # «Возможности в моем регионе» (системный)
    ASK_QUESTION = 'ask_question'        # «Задать вопрос» (системный)

class Page(BaseModel, Generic[T]):
    """Страница списка для пагинации кнопок."""
    items: list[T]
    total: int           # всего элементов (не только на странице)
    page: int            # номер страницы с 0
    page_size: int

class RefItemDTO(ReadDTO):
    id: int
    name: str

# --- Меню и информационные блоки ---
class MenuSectionDTO(ReadDTO):
    """Кнопка главного меню."""
    id: int
    title: str
    kind: MenuKind

class BlockDTO(ReadDTO):
    """Кнопка внутри раздела (заголовок блока)."""
    id: int
    title: str

class BlockDetailDTO(ReadDTO):
    """Подробная информация блока."""
    block_id: int
    title: str
    body: str
    source_url: str | None = None
    region_id: int | None = None       # None = вся Россия

class BlockCreateDTO(BaseModel):
    menu_section_id: int
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    body: str = Field(min_length=1, max_length=TEXT_MAX)
    source_url: str | None = Field(default=None, max_length=URL_MAX)
    region_id: int | None = None       # None = вся Россия

class BlockUpdateDTO(BaseModel):
    """Частичное изменение блока. Что не передано, то не меняется.
    None допустим только для source_url и region_id (очистка:
    убрать источник / сделать блок общероссийским)."""
    id: int
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)
    body: str | None = Field(default=None, min_length=1, max_length=TEXT_MAX)
    source_url: str | None = Field(default=None, max_length=URL_MAX)
    region_id: int | None = None

class SectionCreateDTO(BaseModel):
    """Создание секции"""
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)

class SectionUpdateDTO(BaseModel):
    """Частичное изменение блока. Что не передано, то не меняется"""
    id: int
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)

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

class ProjectDTO(ReadDTO):
    id: int
    author_user_id: int
    title: str
    description: str
    url: str | None
    region: str                 # названия из справочников, для показа
    legal_form: str
    activity_kind: str
    stage: str
    photo_tokens: list[str]
    moderation_status: ModerationStatus
    created_at: datetime

# --- Обращения пользователей ---
class QuestionCreateDTO(BaseModel):
    user_id: int
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    text: str = Field(min_length=1, max_length=TEXT_MAX)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=254)

class QuestionDTO(ReadDTO):
    id: int
    user_id: int
    title: str
    text: str
    phone: str | None
    email: str | None
    answered: bool
    answer_text: str | None
    created_at: datetime
    answered_at: datetime | None