# Базовые классы исключений сервисов

class ServiceError(Exception):
    """Базовое исключение сервисного слоя."""


class ArgumentError(ServiceError):
    """Ошибка с аргументами"""


class DataIntegrityError(ServiceError):
    """Данные из БД/репозитория не соответствуют ожиданиям."""


class NotFoundError(ServiceError):
    """Данные не найдены"""


class OperationError(ServiceError):
    """Ошибка операции"""


class ForbiddenError(ServiceError):
    """Ошибки доступа"""
