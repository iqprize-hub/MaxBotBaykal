from dto import (
    BlockCreateDTO,
    BlockDetailDTO,
    BlockDTO,
    BlockUpdateDTO,
    MenuKind,
    MenuSectionDTO,
    Page,
    SectionCreateDTO,
    SectionUpdateDTO,
)
from exceptions import (
    AdminAuthorizationFailedError,
    BlockNotFoundError,
    InvalidArgumentError,
    InvalidBlockDetailError,
    InvalidBlockError,
    InvalidMenuError,
    SectionNotFoundError,
    SectionOperationError,
)
from repositories import SectionRepository
from services import AdminService


class MenuService:
    _BLOCK_HOLDER_KINDS = frozenset({MenuKind.CONTENT, MenuKind.MY_REGION})
    # У «Лучших практик» и «Задать вопрос» тексты служебные, описание им не нужно.
    _DESCRIBABLE_KINDS = frozenset({MenuKind.CONTENT, MenuKind.MY_REGION})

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
        items, total = await self._repository.blocks(
            section_id, self._page_size, page * self._page_size)
        self._blocks_validate(items, total, page)

        return Page(items=items, total=total, page=page, page_size=self._page_size)

    async def child_blocks(self, parent_block_id: int, page: int = 0) -> Page[BlockDTO]:
        """Блоки, вложенные непосредственно в указанный блок."""
        if page < 0:
            raise InvalidArgumentError("Некорректный номер страницы")
        await self._ensure_block_exists(parent_block_id)
        items, total = await self._repository.child_blocks(
            parent_block_id, self._page_size, page * self._page_size)
        self._blocks_validate(items, total, page)

        return Page(items=items, total=total, page=page, page_size=self._page_size)

    async def region_blocks(
        self, region_id: int | None, page: int = 0, section_id: int | None = None
    ) -> Page[BlockDTO]:
        """Блоки региона; region_id=None — блоки без региона (нужны только администратору).

        section_id (необязательно) ограничивает выборку одним разделом меню.
        """
        if page < 0:
            raise InvalidArgumentError("Некорректный номер страницы")
        items, total = await self._repository.get_by_region_blocks(
            region_id, self._page_size, page * self._page_size, section_id)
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
    async def create_menu_section(self, admin_id: int, data: SectionCreateDTO) -> int:
        await self._ensure_admin(admin_id)
        return await self._repository.create_section(data)

    async def update_section(self, admin_id: int, data: SectionUpdateDTO) -> None:
        """Изменить раздел меню: название (только обычные разделы) и/или описание."""
        await self._ensure_admin(admin_id)
        section = await self._get_section(data.id)
        if data.title is not None and section.kind != MenuKind.CONTENT:
            raise SectionOperationError("Секция системная")
        if data.description is not None and section.kind not in self._DESCRIBABLE_KINDS:
            raise SectionOperationError("У этой секции нет описания")
        await self._repository.update_section(data)

    async def delete_section(self, admin_id: int, section_id: int) -> None:
        await self._ensure_admin(admin_id)
        await self._ensure_editable_section(section_id)
        await self._repository.delete_section(section_id)

    async def block_for_edit(self, admin_id: int, block_id: int) -> BlockDetailDTO:
        """Блок для экрана редактирования.

        В отличие от block_detail не требует, чтобы у блока был текст: блок без описания
        администратор тоже должен уметь открыть и удалить.
        """
        await self._ensure_admin(admin_id)
        block = await self._repository.block_detail(block_id, require_detail=False)
        if block is None:
            raise BlockNotFoundError("Блока не существует")
        return block

    async def nested_blocks_count(self, block_id: int) -> int:
        """Сколько блоков будет удалено вместе с указанным (все уровни вложенности)."""
        await self._ensure_block_exists(block_id)
        return await self._repository.count_nested_blocks(block_id)

    async def create_block(self, admin_id: int, data: BlockCreateDTO) -> int:
        """Создать блок в разделе меню (data.section_id) или внутри другого блока
        (data.parent_block_id)."""
        await self._ensure_admin(admin_id)
        if data.parent_block_id is not None:
            await self._ensure_block_exists(data.parent_block_id)
        else:
            await self._ensure_block_holder_section(data.section_id)
        return await self._repository.create_block(data)

    async def update_block(self, admin_id: int, data: BlockUpdateDTO) -> None:
        await self._ensure_admin(admin_id)
        await self._ensure_block(data.id)
        await self._repository.update_block(data)

    async def delete_block(self, admin_id: int, block_id: int) -> None:
        """Удалить блок вместе со всеми вложенными в него блоками."""
        await self._ensure_admin(admin_id)
        await self._ensure_block_exists(block_id)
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
        if not self.admin_service.is_admin(admin_id):
            raise AdminAuthorizationFailedError("Пользователь не является администратором")

    async def _ensure_block(self, block_id: int) -> None:
        if await self._repository.block_detail(block_id) is None:
            raise BlockNotFoundError("Блока не существует")

    async def _ensure_block_exists(self, block_id: int) -> None:
        """Блок есть в БД (необязательно с текстом, в отличие от _ensure_block)."""
        if await self._repository.block_detail(block_id, require_detail=False) is None:
            raise BlockNotFoundError("Блока не существует")
