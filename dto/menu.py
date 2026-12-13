from enum import StrEnum

from pydantic import BaseModel, Field

from dto.common import (
    TEXT_MAX,
    TITLE_MAX,
    URL_MAX,
    ReadDTO,
)


PHOTOS_MAX = 10   # столько вложений MAX принимает в одном сообщении


# --- Меню и информационные блоки ---
class MenuKind(StrEnum):
    CONTENT = 'content'                  # обычный раздел с блоками
    BEST_PRACTICES = 'best_practices'    # «Лучшие практики» (системный)
    MY_REGION = 'my_region'              # «Возможности в моем регионе» (системный)
    ASK_QUESTION = 'ask_question'        # «Задать вопрос» (системный)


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
    photo_tokens: list[str] = Field(default_factory=list)   # токены MAX, не файлы


class BlockCreateDTO(BaseModel):
    menu_section_id: int
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    body: str = Field(min_length=1, max_length=TEXT_MAX)
    source_url: str | None = Field(default=None, max_length=URL_MAX)
    region_id: int | None = None       # None = вся Россия
    photo_tokens: list[str] = Field(default_factory=list, max_length=PHOTOS_MAX)


class BlockUpdateDTO(BaseModel):
    """Частичное изменение блока. Что не передано, то не меняется.
    None допустим только для source_url и region_id (очистка:
    убрать источник / сделать блок общероссийским)."""
    id: int
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)
    body: str | None = Field(default=None, min_length=1, max_length=TEXT_MAX)
    source_url: str | None = Field(default=None, max_length=URL_MAX)
    region_id: int | None = None
    # Если передан, полностью заменяет фото блока; пустой список — убрать все фото.
    photo_tokens: list[str] | None = Field(default=None, max_length=PHOTOS_MAX)


class SectionCreateDTO(BaseModel):
    """Создание секции"""
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)


class SectionUpdateDTO(BaseModel):
    """Частичное изменение блока. Что не передано, то не меняется"""
    id: int
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)
