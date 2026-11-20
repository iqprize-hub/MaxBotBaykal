class ServiceError(Exception):
    """Базовое исключение сервисного слоя."""

# Базовые классы
class ArgumentError(ServiceError):
    """Ошибка с аргументами"""

class DataIntegrityError(ServiceError):
    """Данные из БД/репозитория не соответствуют ожиданиям."""

class NotFound(ServiceError):
    """Данные не найдены"""
    
class OperationError(ServiceError):
    """Ошибка операции"""

class Forbidden(ServiceError):
    """Ошибки доступа"""

# Классы исключений
class InvalidArgumentError(ArgumentError):
    """Переданы неверные аргументы"""

class AdminAuthorizationFailedError(Forbidden):
    """Пользователь - не админ"""

class InvalidReferenceError(DataIntegrityError):
    def __init__(self, reason: str, item_id: int | None = None):
        self.reason = reason
        self.item_id = item_id
        super().__init__(f"{reason} (id={item_id})" if item_id is not None else reason)

class InvalidMenuError(DataIntegrityError):
    """Меню не соответствует ожиданиям"""
    
class BlockNotFoundError(NotFound):
    """Блок не был найден"""
    
# class BlockOperationError(OperationError):
#     """Ошибка операций с блоками"""
    
class InvalidBlockError(DataIntegrityError):
    """Блок не соответствует ожиданиям"""
    
class InvalidBlockDetailError(DataIntegrityError):
    """Блок информации не найден"""
    
class SectionOperationError(OperationError):
    """Ошибка операции с секциями"""
    
class SectionNotFoundError(NotFound):
    """Секция не найдена"""
