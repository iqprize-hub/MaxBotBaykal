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
        """Получить страницу блоков, лежащих прямо в разделе меню.

        Вложенные блоки (с заполненным ``parent_block_id``) в выборку
        не попадают: они доступны через своих родителей.

        Args:
            section_id: Идентификатор раздела меню.
            limit: Максимальное число блоков на странице.
            offset: Сколько блоков пропустить от начала выборки.

        Returns:
            Кортеж из двух элементов: список DTO блоков текущей страницы
            и общее число подходящих блоков (без учёта ``limit`` и
            ``offset``, удобно для постраничной навигации).
        """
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
        """Получить страницу блоков, вложенных непосредственно в указанный блок.

        Блоки более глубоких уровней вложенности не включаются.

        Args:
            parent_block_id: Идентификатор родительского блока.
            limit: Максимальное число блоков на странице.
            offset: Сколько блоков пропустить от начала выборки.

        Returns:
            Кортеж из двух элементов: список DTO блоков текущей страницы
            и общее число дочерних блоков (без учёта ``limit`` и
            ``offset``).
        """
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
        """Получить страницу блоков указанного региона.

        Блоки без региона отдельно от региональных не смешиваются:
        ``region_id=None`` выбирает именно блоки без региона (обычным
        пользователям они не показываются). Вложенные блоки в выборку
        не попадают.

        Args:
            region_id: Идентификатор региона или ``None`` для блоков
                без региона.
            limit: Максимальное число блоков на странице.
            offset: Сколько блоков пропустить от начала выборки.
            section_id: Если задан, выборка ограничивается одним
                разделом меню. Нужно в админке: блоки без региона есть
                у всех обычных разделов, но интересны только блоки
                раздела «Мой регион».

        Returns:
            Кортеж из двух элементов: список DTO блоков текущей страницы
            и общее число подходящих блоков (без учёта ``limit`` и
            ``offset``).
        """
        # Вложенные блоки доступны через своих родителей, в список региона они не попадают.
        # Для None нужен именно IS NULL: сравнение "== None" через "=" в SQL не сработало бы.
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
        """Получить страницу блоков, подходящих под произвольное условие.

        Общая реализация постраничной выборки для публичных методов
        репозитория. Блоки отсортированы по позиции.

        Args:
            condition: SQL-условие отбора блоков.
            limit: Максимальное число блоков на странице.
            offset: Сколько блоков пропустить от начала выборки.

        Returns:
            Кортеж из двух элементов: список DTO блоков текущей страницы
            и общее число подходящих блоков (без учёта ``limit`` и
            ``offset``).
        """
        async with self._session_factory() as session:
            # Общее количество считаем отдельно, чтобы limit/offset
            # не влияли на результат.
            total = await session.scalar(
                select(func.count(InfoHeaderBlock.block_id)).where(condition)
            )

            # block_id — запасной критерий сортировки: при одинаковых
            # position порядок остаётся стабильным и страницы не «плывут».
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
            # `total or 0`: scalar может вернуть None, приводим к int.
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

    async def block_detail(
        self,
        block_id: int,
        *,
        require_detail: bool = True,
    ) -> BlockDetailDTO | None:
        """Получить блок с текстом, фотографиями и данными о положении в дереве.

        По умолчанию блок без строки в ``detailed_info_header`` считается
        ненайденным: именно так его видит пользователь. С
        ``require_detail=False`` такой блок тоже возвращается (с пустым
        текстом): это нужно администратору, чтобы блок можно было удалить.

        Args:
            block_id: Идентификатор блока.
            require_detail: Если ``True``, блок без подробной информации
                не возвращается. Если ``False``, возвращается с пустым
                текстом и без источника.

        Returns:
            DTO с подробной информацией (заголовок, текст, раздел,
            родитель, число дочерних блоков, источник, регион, токены
            фотографий в заданном порядке) либо ``None``, если блок не
            найден (или у него нет подробной информации при
            ``require_detail=True``).
        """
        async with self._session_factory() as session:
            # isouter=True превращает внутренний JOIN во внешний: блок без
            # записи в detailed_info_header тогда вернётся с detail=None.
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
            # photo_id в сортировке — запасной критерий для стабильного
            # порядка при одинаковых position.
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
        """Посчитать блоки, вложенные в указанный, на всех уровнях.

        Сам блок в результат не входит. Обход дерева выполняется одним
        рекурсивным запросом (CTE).

        Args:
            block_id: Идентификатор корневого блока поддерева.

        Returns:
            Общее число потомков блока на всех уровнях вложенности.
        """
        # Рекурсивный CTE: сначала берём прямых потомков блока,
        # затем на каждом шаге добавляем потомков уже найденных блоков.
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
        """Создать раздел меню.

        Новый раздел создаётся с типом ``MenuKind.CONTENT``.

        Args:
            data: Данные нового раздела. Название и описание обрезаются
                по краям от пробелов; пустое описание сохраняется
                как ``None``.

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
                description=(data.description or "").strip() or None,
            )
            session.add(section)
            # flush отправляет INSERT в БД, чтобы получить
            # автогенерируемый section_id до commit.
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
                название не меняется. Если ``description`` равен
                ``None``, описание не меняется, а пустая строка
                снимает описание.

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

            if data.description is not None:
                # Пустая строка снимает описание.
                section.description = data.description.strip() or None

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
        транзакции. Блок добавляется в конец списка «соседей»: либо
        среди блоков раздела, либо среди дочерних блоков родителя.

        Args:
            data: Данные нового блока: раздел или родительский блок,
                заголовок, текст, источник, регион и токены фотографий.
                Если задан ``parent_block_id``, раздел берётся у
                родителя, а ``section_id`` игнорируется.

        Returns:
            Идентификатор созданного блока.

        Raises:
            ValueError: Если указанный родительский блок не найден.
        """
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
            # Новый блок ставим в конец: позиция на единицу больше максимальной.
            # Если соседей ещё нет, начинаем с 0.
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
        """Обновить информационный блок.

        Изменяются только те поля, которые были явно переданы в DTO.
        Это позволяет отличить «поле не передано» от «поле передано
        со значением ``None``». Если блока (или его подробной информации)
        нет, ничего не происходит.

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
            # Внутренний JOIN: блок без записи в detailed_info_header
            # обновить нельзя, он просто не найдётся.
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
            # model_fields_set содержит только явно переданные поля
            # (механизм pydantic), поэтому можно отличить
            # «не передано» от «передано как None».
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

            # Фотографии заменяются целиком: старые удаляются, затем
            # добавляются новые с пересчитанными позициями.
            if "photo_tokens" in fields and data.photo_tokens is not None:
                await session.execute(delete(BlockPhoto).where(BlockPhoto.block_id == data.id))
                session.add_all(self._photos(data.id, data.photo_tokens))

            await session.commit()

    async def delete_block(self, block_id: int) -> None:
        """Удалить информационный блок.

        Вложенные блоки, подробная информация и фотографии удаляются
        вместе с ним за счёт каскадного удаления на уровне БД
        (``ON DELETE CASCADE``). Если блока с таким идентификатором нет,
        ничего не происходит.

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
            # Строка из БД преобразуется в enum.
            kind=MenuKind(section.kind),
            description=section.description,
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
