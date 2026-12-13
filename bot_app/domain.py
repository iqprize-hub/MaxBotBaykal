from dataclasses import dataclass, field
from urllib.parse import urlsplit

from services import (
    AdminService,
    MenuService,
    ProjectService,
    QuestionService,
    ReferenceService,
)

# Размер страницы в списках с кнопками. Один и тот же для всех сервисов и для
# пагинации справочников (они сервисом не пагинируются).
PAGE_SIZE = 8


@dataclass
class Incoming:
    user_id: int
    event_id: str
    text: str = ""
    callback: str = ""
    photos: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    private: bool = True
    unsupported: bool = False


@dataclass
class Services:
    """Набор сервисов из пакета services, с которыми работает бот."""

    admin: AdminService
    menu: MenuService
    projects: ProjectService
    questions: QuestionService
    references: ReferenceService


def valid_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and not parsed.username
            and not parsed.password
            and not any(ord(char) < 33 for char in value)
        )
    except ValueError:
        return False


def keyboard(*items):
    return [[{"text": label, "callback": payload}] for label, payload in items]


def message(text, buttons=None, photos=None):
    """Исходящее сообщение. Фото передаются только токенами MAX, файлов бот не хранит."""
    return {"text": text, "buttons": buttons or [], "photos": photos or []}
