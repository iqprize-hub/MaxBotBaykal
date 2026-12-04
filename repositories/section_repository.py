from dto import (
    BlockCreateDTO,
    BlockDetailDTO,
    BlockDTO,
    BlockUpdateDTO,
    MenuSectionDTO,
    SectionCreateDTO,
    SectionUpdateDTO,
)


class SectionRepository:
    async def blocks(self, section_id: int, limit: int, offset: int) -> tuple[list[BlockDTO], int]:
        pass

    async def get_by_region_blocks(
        self, region_id: int, limit: int, offset: int
    ) -> tuple[list[BlockDTO], int]:
        pass

    async def get_main_menu(self) -> list[MenuSectionDTO]:
        pass

    async def get_section(self, menu_section_id) -> MenuSectionDTO | None:
        pass

    async def create_section(self, data: SectionCreateDTO) -> int:
        pass

    async def update_section(self, data: SectionUpdateDTO) -> None:
        pass

    async def delete_section(self, section_id: int) -> None:
        pass

    async def block_detail(self, block_id: int) -> BlockDetailDTO | None:
        pass

    async def create_block(self, data: BlockCreateDTO) -> int:
        pass

    async def update_block(self, data: BlockUpdateDTO) -> None:
        pass

    async def delete_block(self, block_id: int) -> None:
        pass
