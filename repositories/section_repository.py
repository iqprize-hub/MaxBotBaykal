from sqlalchemy import delete, func, or_, select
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
        async with self._session_factory() as session:
            condition = InfoHeaderBlock.section_id == section_id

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

    async def get_by_region_blocks(
        self,
        region_id: int,
        limit: int,
        offset: int,
    ) -> tuple[list[BlockDTO], int]:
        async with self._session_factory() as session:
            condition = or_(
                InfoHeaderBlock.region_id == region_id,
                InfoHeaderBlock.region_id.is_(None),
            )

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

    async def block_detail(self, block_id: int) -> BlockDetailDTO | None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(InfoHeaderBlock, DetailedInfoHeader)
                .join(
                    DetailedInfoHeader,
                    DetailedInfoHeader.block_id == InfoHeaderBlock.block_id,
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
            return BlockDetailDTO(
                block_id=block.block_id,
                title=block.header,
                body=detail.answer,
                source_url=detail.source_url,
                region_id=block.region_id,
                photo_tokens=list(photos),
            )

    async def create_section(self, data: SectionCreateDTO) -> int:
        title = data.title.strip() if data.title else ""
        if not title:
            raise ValueError("Название раздела не может быть пустым")

        async with self._session_factory() as session:
            section = MenuSection(
                name=title,
                kind=MenuKind.CONTENT.value,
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
            max_position = await session.scalar(
                select(func.max(InfoHeaderBlock.position)).where(
                    InfoHeaderBlock.section_id == data.menu_section_id
                )
            )
            position = max_position + 1 if max_position is not None else 0

            block = InfoHeaderBlock(
                header=data.title,
                section_id=data.menu_section_id,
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
        )

    @staticmethod
    def _to_block_dto(block: InfoHeaderBlock) -> BlockDTO:
        return BlockDTO(
            id=block.block_id,
            title=block.header,
        )
