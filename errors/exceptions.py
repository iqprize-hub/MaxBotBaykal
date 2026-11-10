class ServiceError(Exception):
    """Базовое исключение сервисного слоя."""


class DataIntegrityError(ServiceError):
    """Данные из БД/репозитория не соответствуют ожиданиям."""


class InvalidReferenceError(DataIntegrityError):
    def __init__(self, reason: str, item_id: int | None = None):
        self.reason = reason
        self.item_id = item_id
        super().__init__(f"{reason} (id={item_id})" if item_id is not None else reason)