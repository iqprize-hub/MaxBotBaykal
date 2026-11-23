import asyncio

from repositories import AdminRepository
from exceptions import AdminsNotFoundError, AdminRemoveError


class AdminService:
    """Сервис админов.
    
    Инвариант: в системе всегда должен быть хотя бы один админ.
    
    Attributes:
        _repository - репозиторий для взаимодействия с таблицей админов
        _cache - кэш списка id админов
        _lock - сериализация write-операций (add/remove/reload);
            чтения (is_admin/ids) выполняются без лока
    """
    def __init__(self, repository: AdminRepository, admin_ids: set[int]):
        self._repository = repository
        self._cache: set[int] = AdminService._check_not_empty_ids(set(admin_ids))
        self._lock = asyncio.Lock()
    
    @classmethod
    async def create(cls, repository: AdminRepository) -> "AdminService":
        return cls(repository, set(await repository.get_all_ids()))
    
    async def reload(self) -> None:
        """Загружает список id админов из БД
        
        Raises:
            AdminsNotFoundError: если в БД нет ни одного админа (кэш не меняется)"""
        async with self._lock:
            ids = set(await self._repository.get_all_ids())
            self._cache = self._check_not_empty_ids(ids)
    
    def is_admin(self, user_id: int) -> bool:
        return user_id in self._cache
    
    def ids(self) -> frozenset[int]:
        return frozenset(self._cache)
    
    async def add(self, user_id: int) -> None:
        async with self._lock:
            if self.is_admin(user_id):
                return
            await self._repository.add(user_id)
            self._cache.add(user_id)
    
    async def remove(self, user_id: int) -> None:
        """Удаляет пользователя из списка администраторов
        
        Если пользователь не является админом — no-op.
        Raises:
            AdminRemoveError: если это последний админ"""
        async with self._lock: 
            if user_id not in self._cache:
                return
            if len(self._cache) <= 1:
                raise AdminRemoveError("Нельзя удалить единственного админа")
            await self._repository.remove(user_id)
            self._cache.discard(user_id)
    
    @staticmethod
    def _check_not_empty_ids(ids: set[int]) -> set[int]:
        if not ids:
            raise AdminsNotFoundError("Не найдено пользователей-администраторов")
        return ids