from dto import (
    BlockCreateDTO, BlockDetailDTO, BlockDTO, BlockUpdateDTO,
    MenuKind, MenuSectionDTO, Page, SectionCreateDTO, SectionUpdateDTO,
)
from exceptions.exceptions import (
    AdminAuthorizationFailedError, BlockNotFoundError,
    InvalidArgumentError, InvalidBlockDetailError, InvalidBlockError,
    InvalidMenuError, SectionNotFoundError, SectionOperationError,
)
from repositories import SectionRepository
from services import AdminService


class MenuService:
    _BLOCK_HOLDER_KINDS = frozenset({MenuKind.CONTENT, MenuKind.MY_REGION})
    
    def __init__(self, admin_service: AdminService, repository: SectionRepository, page_size: int):
        self.admin_service = admin_service
        self._repository = repository
        self._page_size = page_size
        
    # Для пользователей
    async def main_menu(self) -> list[MenuSectionDTO]:
        sections = await self._repository.get_main_menu()
        if not sections:
            raise InvalidMenuError("Меню пустая")
        for item in sections:
            if not item.title.strip():
                raise InvalidMenuError(f"У элемента меню с id {item.id} нет имени")
                
        return sections
        
    async def section_blocks(self, section_id: int, page: int = 0) -> Page[BlockDTO]:
        if page < 0:
            raise InvalidArgumentError("Некорректный номер страницы")
        items, total = await self._repository.blocks(section_id, self._page_size, page * self._page_size)
        self._blocks_validate(items, total, page)
    
        return Page(items=items, total=total, page=page, page_size=self._page_size)
    
    async def region_blocks(self, region_id: int, page: int = 0) -> Page[BlockDTO]:
        if page < 0:
            raise InvalidArgumentError("Некорректный номер страницы")
        items, total = await self._repository.get_by_region_blocks(region_id, self._page_size, page * self._page_size)
        self._blocks_validate(items, total, page)
            
        return Page(items=items, total=total, page=page, page_size=self._page_size)
    
    async def block_detail(self, block_id: int) -> BlockDetailDTO:
        block_detail = await self._repository.block_detail(block_id)
        if block_detail is None:
            raise BlockNotFoundError("Блок с информацией не найден")
        if not block_detail.title.strip():
            raise InvalidBlockDetailError("Название блока пустое")
        if not block_detail.body.strip():
            raise InvalidBlockDetailError("Блок не содержит информацию")
        return block_detail

    # для админов (права проверяются через AdminFilter)
    async def create_section(self, admin_id: int, data: SectionCreateDTO) -> int:
        await self._ensure_admin(admin_id)
        return await self._repository.create_section(data)
    
    async def update_section(self, admin_id: int, data: SectionUpdateDTO) -> None:
        await self._ensure_admin(admin_id)
        await self._ensure_editable_section(data.id)
        await self._repository.update_section(data)
    
    async def delete_section(self, admin_id: int, section_id: int) -> None:
        await self._ensure_admin(admin_id)
        await self._ensure_editable_section(section_id)
        await self._repository.delete_section(section_id)
        
    async def create_block(self, admin_id: int, data: BlockCreateDTO) -> int:
        await self._ensure_admin(admin_id)
        await self._ensure_block_holder_section(data.menu_section_id)
        return await self._repository.create_block(data)
    
    async def update_block(self, admin_id: int, data: BlockUpdateDTO) -> None:
        await self._ensure_admin(admin_id)
        await self._ensure_block(data.id)
        await self._repository.update_block(data)
    
    async def delete_block(self, admin_id: int, block_id: int) -> None:
        await self._ensure_admin(admin_id)
        await self._ensure_block(block_id)
        await self._repository.delete_block(block_id)
    
    # Вспомогательные методы
    @staticmethod
    def _blocks_validate(items: list[BlockDTO], total: int, page: int) -> None:
        if total > 0 and not items:
            if page == 0:
                raise InvalidBlockError("Страница пустая")
            raise InvalidArgumentError("Некорректный номер страницы")
        for item in items:
            if not item.title.strip():
                raise InvalidBlockError(f"У блока с id {item.id} пустое имя")
    
    async def _get_section(self, section_id: int) -> MenuSectionDTO:
        section = await self._repository.get_section(section_id)
        if section is None:
            raise SectionNotFoundError(f"Секция с id {section_id} не найдена")
        return section
    
    async def _ensure_editable_section(self, section_id: int) -> None:
        current_section = await self._get_section(section_id)
        if current_section.kind != MenuKind.CONTENT:
            raise SectionOperationError("Секция системная")
    
    async def _ensure_block_holder_section(self, section_id: int) -> None:
        current_section = await self._get_section(section_id)
        if current_section.kind not in self._BLOCK_HOLDER_KINDS:
            raise SectionOperationError("Секция не содержит блоков")
    
    async def _ensure_admin(self, admin_id: int) -> None:
        if not await self.admin_service.is_admin(admin_id):
            raise AdminAuthorizationFailedError("Пользователь не является администратором")
        
    async def _ensure_block(self, block_id: int) -> None:
        if await self._repository.block_detail(block_id) is None:
            raise BlockNotFoundError("Блока не существует")