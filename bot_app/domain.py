from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit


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
    admin: Any
    menu: Any
    projects: Any
    questions: Any
    references: Any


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


def message(text, buttons=None, photos=None, files=None):
    return {"text": text, "buttons": buttons or [], "photos": photos or [], "files": files or []}
