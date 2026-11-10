from dto import RefItemDTO
from repositories import ReferenceRepository
from errors.exceptions import InvalidReferenceError
from collections.abc import Awaitable, Callable


class ReferenceService:
    def __init__(self, repository: ReferenceRepository):
        self._repository = repository
        self._cache: dict[str, list[RefItemDTO]] = {}
    
    async def regions(self) -> list[RefItemDTO]:
        return await self._get("region", self._repository.get_regions)

    async def legal_forms(self) -> list[RefItemDTO]:
        return await self._get("legal form", self._repository.get_legal_forms)

    async def activity_kinds(self) -> list[RefItemDTO]:
        return await self._get("activity kind", self._repository.get_activity_kinds)
    
    async def stages(self) -> list[RefItemDTO]:
        return await self._get("stage", self._repository.get_stages)
    
    async def _get(self, entity: str, fetch: Callable[[], Awaitable[list[RefItemDTO]]]) -> list[RefItemDTO]:
        if entity not in self._cache:
            items = await fetch()
            self._validate(items, entity)
            self._cache[entity] = items
        return self._cache[entity]
    
    @staticmethod
    def _validate(items: list[RefItemDTO], entity: str) -> None:
        if not items:
            raise InvalidReferenceError(f"{entity} reference is empty")
        for item in items:
            if item.id <= 0:
                raise InvalidReferenceError(f"invalid {entity} id", item.id)
            if not item.name.strip():
                raise InvalidReferenceError(f"empty {entity} name", item.id)