from enum import StrEnum
from typing import Self

from pydantic import BaseModel, Field, model_validator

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
    description: str | None = None     # текст экрана раздела; None — стандартная подпись


class BlockDTO(ReadDTO):
    """Кнопка внутри раздела (заголовок блока)."""
    id: int
    title: str


class BlockDetailDTO(ReadDTO):
    """Подробная информация блока."""
    block_id: int
    title: str
    body: str
    section_id: int                    # раздел меню, к которому относится всё дерево блока
    parent_block_id: int | None = None   # None = блок лежит прямо в разделе меню
    children_count: int = 0            # сколько блоков вложено непосредственно в этот
    source_url: str | None = None
    region_id: int | None = None       # None = вся Россия
    photo_tokens: list[str] = Field(default_factory=list)   # токены MAX, не файлы


class BlockCreateDTO(BaseModel):
    """Создание блока. Родитель задаётся ровно одним способом:
    section_id — блок кладётся прямо в раздел меню,
    parent_block_id — блок вкладывается в другой блок (раздел наследуется от него)."""
    section_id: int | None = None
    parent_block_id: int | None = None
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    body: str = Field(min_length=1, max_length=TEXT_MAX)
    source_url: str | None = Field(default=None, max_length=URL_MAX)
    region_id: int | None = None       # None = вся Россия
    photo_tokens: list[str] = Field(default_factory=list, max_length=PHOTOS_MAX)

    @model_validator(mode="after")
    def _exactly_one_parent(self) -> Self:
        if (self.section_id is None) == (self.parent_block_id is None):
            raise ValueError("Нужно указать ровно одно из полей: section_id или parent_block_id")
        return self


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
    description: str | None = Field(default=None, max_length=TEXT_MAX)


class SectionUpdateDTO(BaseModel):
    """Частичное изменение блока. Что не передано, то не меняется"""
    id: int
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)
    # None — не менять; пустая строка — убрать описание.
    description: str | None = Field(default=None, max_length=TEXT_MAX)
