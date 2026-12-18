from sqlalchemy import ColumnElement, and_, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import BlockPhoto, DetailedInfoHeader, InfoHeaderBlock, MenuSection
from dto import (
    BlockCreateDTO,
    BlockDetailDTO,
    BlockDTO,
    BlockUpdateDTO,
    MenuKind,
    MenuSectionDTO,
    SectionCreateDTO,
    SectionUpdateDTO,
)


class SectionRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def blocks(
        self,
        section_id: int,
        limit: int,
        offset: int,
    ) -> tuple[list[BlockDTO], int]:
        """Блоки, лежащие прямо в разделе меню (вложенные сюда не попадают)."""
        return await self._blocks_page(
            and_(
                InfoHeaderBlock.section_id == section_id,
                InfoHeaderBlock.parent_block_id.is_(None),
            ),
            limit,
            offset,
        )

    async def child_blocks(
        self,
        parent_block_id: int,
        limit: int,
        offset: int,
    ) -> tuple[list[BlockDTO], int]:
        """Блоки, вложенные непосредственно в указанный блок."""
        return await self._blocks_page(
            InfoHeaderBlock.parent_block_id == parent_block_id,
            limit,
            offset,
        )

    async def get_by_region_blocks(
        self,
        region_id: int | None,
        limit: int,
        offset: int,
        section_id: int | None = None,
    ) -> tuple[list[BlockDTO], int]:
        """Блоки региона. region_id=None — блоки без региона (пользователям не показываются).

        section_id ограничивает выборку одним разделом меню (нужно в админке: блоки без региона
        есть у всех обычных разделов, но интересны только блоки раздела «Мой регион»).
        """
        # Вложенные блоки доступны через своих родителей, в список региона они не попадают.
        region = (
            InfoHeaderBlock.region_id.is_(None)
            if region_id is None
            else InfoHeaderBlock.region_id == region_id
        )
        conditions = [region, InfoHeaderBlock.parent_block_id.is_(None)]
        if section_id is not None:
            conditions.append(InfoHeaderBlock.section_id == section_id)
        return await self._blocks_page(
            and_(*conditions),
            limit,
            offset,
        )

    async def _blocks_page(
        self,
        condition: ColumnElement[bool],
        limit: int,
        offset: int,
    ) -> tuple[list[BlockDTO], int]:
        async with self._session_factory() as session:
            total = await session.scalar(
                select(func.count(InfoHeaderBlock.block_id)).where(condition)
            )

            result = await session.execute(
                select(InfoHeaderBlock)
                .where(condition)
                .order_by(
                    InfoHeaderBlock.position,
                    InfoHeaderBlock.block_id,
                )
                .limit(limit)
                .offset(offset)
            )

            items = [self._to_block_dto(block) for block in result.scalars().all()]
            return items, int(total or 0)

    async def get_main_menu(self) -> list[MenuSectionDTO]:
        async with self._session_factory() as session:
            result = await session.execute(select(MenuSection).order_by(MenuSection.section_id))

            return [self._to_section_dto(section) for section in result.scalars().all()]

    async def get_section(self, menu_section_id: int) -> MenuSectionDTO | None:
        async with self._session_factory() as session:
            section = await session.get(MenuSection, menu_section_id)

            if section is None:
                return None

            return self._to_section_dto(section)

    async def block_detail(
        self,
        block_id: int,
        *,
        require_detail: bool = True,
    ) -> BlockDetailDTO | None:
        """Блок с текстом, фото и данными о положении в дереве.

        По умолчанию блок без строки в detailed_info_header считается ненайденным: именно
        так его видит пользователь. С require_detail=False такой блок тоже возвращается
        (с пустым текстом) — это нужно администратору, чтобы блок можно было удалить.
        """
        async with self._session_factory() as session:
            result = await session.execute(
                select(InfoHeaderBlock, DetailedInfoHeader)
                .join(
                    DetailedInfoHeader,
                    DetailedInfoHeader.block_id == InfoHeaderBlock.block_id,
                    isouter=not require_detail,
                )
                .where(InfoHeaderBlock.block_id == block_id)
            )
            row = result.one_or_none()

            if row is None:
                return None

            block, detail = row
            photos = await session.scalars(
                select(BlockPhoto.token)
                .where(BlockPhoto.block_id == block_id)
                .order_by(BlockPhoto.position, BlockPhoto.photo_id)
            )
            children_count = await session.scalar(
                select(func.count(InfoHeaderBlock.block_id)).where(
                    InfoHeaderBlock.parent_block_id == block_id
                )
            )
            return BlockDetailDTO(
                block_id=block.block_id,
                title=block.header,
                body=detail.answer if detail else "",
                section_id=block.section_id,
                parent_block_id=block.parent_block_id,
                children_count=int(children_count or 0),
                source_url=detail.source_url if detail else None,
                region_id=block.region_id,
                photo_tokens=list(photos),
            )

    async def count_nested_blocks(self, block_id: int) -> int:
        """Сколько блоков вложено в указанный на всех уровнях (сам блок не считается)."""
        tree = (
            select(InfoHeaderBlock.block_id)
            .where(InfoHeaderBlock.parent_block_id == block_id)
            .cte("block_tree", recursive=True)
        )
        tree = tree.union_all(
            select(InfoHeaderBlock.block_id).where(
                InfoHeaderBlock.parent_block_id == tree.c.block_id
            )
        )

        async with self._session_factory() as session:
            total = await session.scalar(select(func.count()).select_from(tree))
            return int(total or 0)

    async def create_section(self, data: SectionCreateDTO) -> int:
        title = data.title.strip() if data.title else ""
        if not title:
            raise ValueError("Название раздела не может быть пустым")

        async with self._session_factory() as session:
            section = MenuSection(
                name=title,
                kind=MenuKind.CONTENT.value,
                description=(data.description or "").strip() or None,
            )
            session.add(section)
            await session.flush()

            section_id = section.section_id
            await session.commit()
            return section_id

    async def update_section(self, data: SectionUpdateDTO) -> None:
        async with self._session_factory() as session:
            section = await session.get(MenuSection, data.id)
            if section is None:
                return

            if data.title is not None:
                title = data.title.strip()
                if not title:
                    raise ValueError("Название раздела не может быть пустым")
                section.name = title

            if data.description is not None:
                # Пустая строка снимает описание.
                section.description = data.description.strip() or None

            await session.commit()

    async def delete_section(self, section_id: int) -> None:
        async with self._session_factory() as session:
            section = await session.get(MenuSection, section_id)
            if section is None:
                return

            await session.delete(section)
            await session.commit()

    async def create_block(self, data: BlockCreateDTO) -> int:
        async with self._session_factory() as session:
            if data.parent_block_id is not None:
                parent = await session.get(InfoHeaderBlock, data.parent_block_id)
                if parent is None:
                    raise ValueError("Родительский блок не найден")

                # Вложенный блок всегда относится к тому же разделу меню, что и родитель.
                section_id = parent.section_id
                siblings = InfoHeaderBlock.parent_block_id == data.parent_block_id
            else:
                section_id = data.section_id
                siblings = and_(
                    InfoHeaderBlock.section_id == section_id,
                    InfoHeaderBlock.parent_block_id.is_(None),
                )

            # Позиция считается среди «соседей»: блоков с тем же родителем.
            max_position = await session.scalar(
                select(func.max(InfoHeaderBlock.position)).where(siblings)
            )
            position = max_position + 1 if max_position is not None else 0

            block = InfoHeaderBlock(
                header=data.title,
                section_id=section_id,
                parent_block_id=data.parent_block_id,
                position=position,
                region_id=data.region_id,
            )
            session.add(block)

            # Сначала получаем block_id: подробная информация ссылается на него.
            await session.flush()

            block_id = block.block_id
            session.add(
                DetailedInfoHeader(
                    block_id=block_id,
                    answer=data.body,
                    source_url=data.source_url,
                )
            )
            session.add_all(self._photos(block_id, data.photo_tokens))
            await session.commit()
            return block_id

    async def update_block(self, data: BlockUpdateDTO) -> None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(InfoHeaderBlock, DetailedInfoHeader)
                .join(
                    DetailedInfoHeader,
                    DetailedInfoHeader.block_id == InfoHeaderBlock.block_id,
                )
                .where(InfoHeaderBlock.block_id == data.id)
            )
            row = result.one_or_none()

            if row is None:
                return

            block, detail = row
            fields = data.model_fields_set

            if "title" in fields and data.title is not None:
                title = data.title.strip()
                if not title:
                    raise ValueError("Название блока не может быть пустым")
                block.header = title

            if "body" in fields and data.body is not None:
                body = data.body.strip()
                if not body:
                    raise ValueError("Содержимое блока не может быть пустым")
                detail.answer = body

            if "source_url" in fields:
                detail.source_url = data.source_url

            if "region_id" in fields:
                block.region_id = data.region_id

            if "photo_tokens" in fields and data.photo_tokens is not None:
                await session.execute(delete(BlockPhoto).where(BlockPhoto.block_id == data.id))
                session.add_all(self._photos(data.id, data.photo_tokens))

            await session.commit()

    async def delete_block(self, block_id: int) -> None:
        """Удалить блок. Вложенные блоки, тексты и фото удаляет БД каскадом (ON DELETE CASCADE)."""
        async with self._session_factory() as session:
            block = await session.get(InfoHeaderBlock, block_id)
            if block is None:
                return

            await session.delete(block)
            await session.commit()

    @staticmethod
    def _photos(block_id: int, tokens: list[str]) -> list[BlockPhoto]:
        return [
            BlockPhoto(block_id=block_id, token=token, position=position)
            for position, token in enumerate(tokens)
        ]

    @staticmethod
    def _to_section_dto(section: MenuSection) -> MenuSectionDTO:
        return MenuSectionDTO(
            id=section.section_id,
            title=section.name,
            kind=MenuKind(section.kind),
            description=section.description,
        )

    @staticmethod
    def _to_block_dto(block: InfoHeaderBlock) -> BlockDTO:
        return BlockDTO(
            id=block.block_id,
            title=block.header,
        )
