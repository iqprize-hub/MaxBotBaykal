from dto import RefItemDTO


class ReferenceRepository:
    async def get_regions() -> list[RefItemDTO]:
        pass
    async def get_legal_forms() -> list[RefItemDTO]:
        pass
    async def get_activity_kinds() -> list[RefItemDTO]:
        pass
    async def  get_stages() -> list[RefItemDTO]:
        pass
