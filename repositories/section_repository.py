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
    """Репозиторий для работы с разделами меню и информационными блоками.

    Инкапсулирует доступ к таблицам ``menu_sections``,
    ``info_header_blocks``, ``detailed_info_header`` и ``block_photo``.
    Наружу отдаёт DTO, а не ORM-модели. Для каждой операции открывается
    отдельная короткая сессия.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Создать репозиторий.

        Args:
            session_factory: Фабрика асинхронных сессий SQLAlchemy.
        """
        self._session_factory = session_factory

    async def blocks(
        self,
        section_id: int,
        limit: int,
        offset: int,
    ) -> tuple[list[BlockDTO], int]:
        """Получить страницу блоков указанного раздела.

        Блоки отсортированы по позиции внутри раздела.

        Args:
            section_id: Идентификатор раздела меню.
            limit: Максимальное число блоков на странице.
            offset: Сколько блоков пропустить от начала выборки.

        Returns:
            Кортеж из двух элементов: список DTO блоков текущей страницы
            и общее число блоков в разделе (без учёта ``limit`` и
            ``offset``, удобно для постраничной навигации).
        """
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
        """Получить страницу блоков, доступных для указанного региона.

        В выборку попадают блоки, привязанные к этому региону, а также
        общие блоки без привязки к региону (``region_id`` равен ``None``).

        Args:
            region_id: Идентификатор региона.
            limit: Максимальное число блоков на странице.
            offset: Сколько блоков пропустить от начала выборки.

        Returns:
            Кортеж из двух элементов: список DTO блоков текущей страницы
            и общее число подходящих блоков (без учёта ``limit`` и
            ``offset``).
        """
        async with self._session_factory() as session:
            # Блоки без региона считаются общими и показываются
            # во всех регионах.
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
        """Получить все разделы главного меню.

        Returns:
            Список DTO разделов, отсортированный по идентификатору
            (то есть в порядке создания).
        """
        async with self._session_factory() as session:
            result = await session.execute(select(MenuSection).order_by(MenuSection.section_id))

            return [self._to_section_dto(section) for section in result.scalars().all()]

    async def get_section(self, menu_section_id: int) -> MenuSectionDTO | None:
        """Получить раздел меню по идентификатору.

        Args:
            menu_section_id: Идентификатор раздела.

        Returns:
            DTO раздела либо ``None``, если раздел не найден.
        """
        async with self._session_factory() as session:
            section = await session.get(MenuSection, menu_section_id)

            if section is None:
                return None

            return self._to_section_dto(section)

    async def block_detail(self, block_id: int) -> BlockDetailDTO | None:
        """Получить подробную информацию о блоке.

        Объединяет данные блока, его подробный ответ и фотографии.

        Args:
            block_id: Идентификатор блока.

        Returns:
            DTO с подробной информацией (заголовок, текст, источник,
            регион, токены фотографий в заданном порядке) либо ``None``,
            если блок не найден или у него нет подробной информации.
        """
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
        """Создать раздел меню.

        Новый раздел создаётся с типом ``MenuKind.CONTENT``.

        Args:
            data: Данные нового раздела. Название обрезается по краям
                от пробелов.

        Returns:
            Идентификатор созданного раздела.

        Raises:
            ValueError: Если название пустое или состоит из пробелов.
        """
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
        """Обновить раздел меню.

        Изменяются только переданные поля. Если раздела с таким
        идентификатором нет, ничего не происходит.

        Args:
            data: Данные для обновления. Если ``title`` равен ``None``,
                название не меняется.

        Raises:
            ValueError: Если новое название пустое или состоит
                из пробелов.
        """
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
        """Удалить раздел меню.

        Блоки раздела, их подробная информация и фотографии удаляются
        вместе с ним за счёт каскадного удаления на уровне БД
        (``ON DELETE CASCADE``). Если раздела с таким идентификатором
        нет, ничего не происходит.

        Args:
            section_id: Идентификатор раздела.
        """
        async with self._session_factory() as session:
            section = await session.get(MenuSection, section_id)
            if section is None:
                return

            await session.delete(section)
            await session.commit()

    async def create_block(self, data: BlockCreateDTO) -> int:
        """Создать информационный блок с подробной информацией и фото.

        Блок, его подробный ответ и фотографии сохраняются в одной
        транзакции. Блок добавляется в конец раздела.

        Args:
            data: Данные нового блока: раздел, заголовок, текст,
                источник, регион и токены фотографий.

        Returns:
            Идентификатор созданного блока.
        """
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
        """Обновить информационный блок.

        Изменяются только те поля, которые были явно переданы в DTO.

        Args:
            data: Данные для обновления. Поведение по полям:
                ``title`` и ``body`` меняются, если переданы и не равны
                ``None``; ``source_url`` и ``region_id`` меняются, если
                переданы, при этом ``None`` сбрасывает значение;
                ``photo_tokens`` при передаче полностью заменяет набор
                фотографий блока.

        Raises:
            ValueError: Если новый заголовок или текст пустые либо
                состоят из пробелов.
        """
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

            # Для source_url и region_id None — допустимое значение,
            # поэтому проверяется только факт передачи поля.
            if "source_url" in fields:
                detail.source_url = data.source_url

            if "region_id" in fields:
                block.region_id = data.region_id

            if "photo_tokens" in fields and data.photo_tokens is not None:
                await session.execute(delete(BlockPhoto).where(BlockPhoto.block_id == data.id))
                session.add_all(self._photos(data.id, data.photo_tokens))

            await session.commit()

    async def delete_block(self, block_id: int) -> None:
        """Удалить информационный блок.

        Подробная информация и фотографии блока удаляются вместе с ним.
        Если блока с таким идентификатором нет, ничего не происходит.

        Args:
            block_id: Идентификатор блока.
        """
        async with self._session_factory() as session:
            block = await session.get(InfoHeaderBlock, block_id)
            if block is None:
                return

            await session.delete(block)
            await session.commit()

    @staticmethod
    def _photos(block_id: int, tokens: list[str]) -> list[BlockPhoto]:
        """Создать ORM-объекты фотографий блока.

        Args:
            block_id: Идентификатор блока, к которому относятся фото.
            tokens: Токены фотографий в нужном порядке.

        Returns:
            Список объектов ``BlockPhoto``. Позиция каждого фото
            равна его индексу в списке ``tokens``.
        """
        return [
            BlockPhoto(block_id=block_id, token=token, position=position)
            for position, token in enumerate(tokens)
        ]

    @staticmethod
    def _to_section_dto(section: MenuSection) -> MenuSectionDTO:
        """Преобразовать ORM-модель раздела в DTO.

        Args:
            section: ORM-модель раздела меню.

        Returns:
            DTO раздела.

        Raises:
            ValueError: Если тип раздела в БД не соответствует ни
                одному значению ``MenuKind``.
        """
        return MenuSectionDTO(
            id=section.section_id,
            title=section.name,
            kind=MenuKind(section.kind),
        )

    @staticmethod
    def _to_block_dto(block: InfoHeaderBlock) -> BlockDTO:
        """Преобразовать ORM-модель блока в краткое DTO.

        Args:
            block: ORM-модель информационного блока.

        Returns:
            DTO блока (только идентификатор и заголовок).
        """
        return BlockDTO(
            id=block.block_id,
            title=block.header,
        )