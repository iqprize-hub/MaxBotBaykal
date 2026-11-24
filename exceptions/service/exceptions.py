# Классы исключений сервисов

from service import (
    ArgumentError,
    DataIntegrityError,
    ForbiddenError,
    NotFoundError,
    OperationError,
)


class InvalidArgumentError(ArgumentError):
    """Переданы неверные аргументы"""

class AdminAuthorizationFailedError(ForbiddenError):
    """Пользователь - не админ"""

class AdminsNotFoundError(NotFoundError):
    """Не найдено пользователей-администраторов"""

class AdminRemoveError(OperationError):
    """Ошибка удаления админа"""

class InvalidReferenceError(DataIntegrityError):
    def __init__(self, reason: str, item_id: int | None = None):
        self.reason = reason
        self.item_id = item_id
        super().__init__(f"{reason} (id={item_id})" if item_id is not None else reason)

class InvalidMenuError(DataIntegrityError):
    """Меню не соответствует ожиданиям"""

class BlockNotFoundError(NotFoundError):
    """Блок не был найден"""

class InvalidBlockError(DataIntegrityError):
    """Блок не соответствует ожиданиям"""

class InvalidBlockDetailError(DataIntegrityError):
    """Блок информации не соответствует ожиданиям"""

class SectionOperationError(OperationError):
    """Ошибка операции с секциями"""

class SectionNotFoundError(NotFoundError):
    """Секция не найдена"""

class ProjectNotFoundError(NotFoundError):
    """Проект не был найден"""

class QuestionNotFoundError(NotFoundError):
    """Обращение не было найдено"""

class QuestionOperationError(OperationError):
    """Ошибка операции с вопросами пользователей"""
