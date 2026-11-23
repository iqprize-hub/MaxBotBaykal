from dto import RefItemDTO, RefKind
from repositories import ReferenceRepository
from errors.exceptions import InvalidReferenceError
from collections.abc import Awaitable, Callable


class ReferenceService:
    def __init__(self, repository: ReferenceRepository):
        self._repository = repository
        self._cache: dict[str, list[RefItemDTO]] = {}
    
    async def regions(self) -> list[RefItemDTO]:
        return await self._get(RefKind.REGION, self._repository.get_regions)

    async def legal_forms(self) -> list[RefItemDTO]:
        return await self._get(RefKind.LEGAL_FORM, self._repository.get_legal_forms)

    async def activity_kinds(self) -> list[RefItemDTO]:
        return await self._get(RefKind.ACTIVITY_KIND, self._repository.get_activity_kinds)
    
    async def stages(self) -> list[RefItemDTO]:
        return await self._get(RefKind.STAGE, self._repository.get_stages)
    
    async def _get(self, entity: str, fetch: Callable[[], Awaitable[list[RefItemDTO]]]) -> list[RefItemDTO]:
        if entity not in self._cache:
            items = await fetch()
            self._validate(items, entity)
            self._cache[entity] = items
        return self._cache[entity]
    
    @staticmethod
    def _validate(items: list[RefItemDTO], entity: str) -> None:
        if not items:
            raise InvalidReferenceError(f"{entity} референс пустой")
        for item in items:
            if item.id < 0:
                raise InvalidReferenceError(f"Некорректный id у референса {entity}", item.id)
            if not item.name.strip():
                raise InvalidReferenceError(f"У реферернса {entity} пустое имя", item.id)
            
    async def item_exists_by_id(self, target_id: int, item_kind: RefKind) -> bool:
        fetchers = {
            RefKind.REGION: self.regions,
            RefKind.LEGAL_FORM: self.legal_forms,
            RefKind.ACTIVITY_KIND: self.activity_kinds,
            RefKind.STAGE: self.stages 
        }
        
        fetch = fetchers.get(item_kind)
        if fetch is None:
            raise InvalidReferenceError(f"Неизвестный тип референса {item_kind}")
        
        items = await fetch()
        return any(item.id == target_id for item in items)