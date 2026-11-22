from enum import StrEnum
from typing import Generic, TypeVar
from pydantic import BaseModel, ConfigDict

T = TypeVar("T")

# Ограничение размера страницы
PAGE_MAX = 10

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
    

class Page(BaseModel, Generic[T]):
    """Страница списка для пагинации кнопок."""
    items: list[T]
    total: int           # всего элементов (не только на странице)
    page: int            # номер страницы с 0
    page_size: int


class RefItemDTO(ReadDTO):
    id: int
    name: str
    
class RefKind(StrEnum):
    REGION = 'region'
    LEGAL_FORM = 'legal_form'
    ACTIVITY_KIND = 'activity_kind'
    STAGE = 'stage'