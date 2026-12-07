import pytest
import pytest_asyncio

from db import Database
from db.models import (
    DetailedInfoHeader,
    InfoHeaderBlock,
    MenuSection,
    Region,
)
from dto import (
    BlockCreateDTO,
    BlockUpdateDTO,
    SectionCreateDTO,
    SectionUpdateDTO,
)
from repositories import SectionRepository


@pytest_asyncio.fixture
async def seeded_db(db: Database) -> Database:
    async with db.session_factory() as session:
        session.add_all(
            [
                MenuSection(section_id=1, name="Информация", kind="content"),
                MenuSection(section_id=2, name="Мой регион", kind="my_region"),
                Region(region_id=1, region_name="Бурятия"),
                Region(region_id=2, region_name="Якутия"),
            ]
        )
        await session.flush()

        session.add_all(
            [
                InfoHeaderBlock(
                    block_id=1,
                    header="Общий контент",
                    section_id=1,
                    position=2,
                ),
                InfoHeaderBlock(
                    block_id=2,
                    header="Контент Бурятии",
                    section_id=1,
                    position=1,
                    region_id=1,
                ),
                InfoHeaderBlock(
                    block_id=3,
                    header="Возможности Бурятии",
                    section_id=2,
                    position=1,
                    region_id=1,
                ),
                InfoHeaderBlock(
                    block_id=4,
                    header="Возможности Якутии",
                    section_id=2,
                    position=1,
                    region_id=2,
                ),
                InfoHeaderBlock(
                    block_id=5,
                    header="Общероссийские возможности",
                    section_id=2,
                    position=0,
                ),
            ]
        )
        await session.flush()

        session.add(
            DetailedInfoHeader(
                block_id=3,
                answer="Подробная информация",
                source_url="https://example.com",
            )
        )
        await session.commit()

    return db


@pytest.mark.asyncio
async def test_main_menu_and_section(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)

    menu = await repository.get_main_menu()
    section = await repository.get_section(1)

    assert [item.id for item in menu] == [1, 2]
    assert section is not None
    assert section.title == "Информация"


@pytest.mark.asyncio
async def test_blocks_pagination(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)

    first_page, first_total = await repository.blocks(1, limit=1, offset=0)
    second_page, second_total = await repository.blocks(1, limit=1, offset=1)

    assert first_total == 2
    assert second_total == 2
    assert [item.id for item in first_page] == [2]
    assert [item.id for item in second_page] == [1]


@pytest.mark.asyncio
async def test_region_blocks_include_common(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)

    items, total = await repository.get_by_region_blocks(1, limit=10, offset=0)

    assert total == 4
    assert {item.id for item in items} == {1, 2, 3, 5}


@pytest.mark.asyncio
async def test_block_detail(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)

    detail = await repository.block_detail(3)

    assert detail is not None
    assert detail.body == "Подробная информация"
    assert detail.region_id == 1
    assert await repository.block_detail(999) is None


@pytest.mark.asyncio
async def test_section_crud(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)

    section_id = await repository.create_section(SectionCreateDTO(title="Новый раздел"))

    section = await repository.get_section(section_id)
    assert section is not None
    assert section.title == "Новый раздел"

    await repository.update_section(SectionUpdateDTO(id=section_id, title="Обновлённый раздел"))

    section = await repository.get_section(section_id)
    assert section is not None
    assert section.title == "Обновлённый раздел"

    await repository.delete_section(section_id)

    assert await repository.get_section(section_id) is None


@pytest.mark.asyncio
async def test_block_crud(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)

    block_id = await repository.create_block(
        BlockCreateDTO(
            menu_section_id=2,
            title="Новый блок",
            body="Первоначальный текст",
            source_url="https://example.com/new",
            region_id=1,
        )
    )

    detail = await repository.block_detail(block_id)
    assert detail is not None
    assert detail.title == "Новый блок"
    assert detail.body == "Первоначальный текст"
    assert detail.region_id == 1

    await repository.update_block(
        BlockUpdateDTO(
            id=block_id,
            title="Обновлённый блок",
            body="Новый текст",
            source_url=None,
            region_id=None,
        )
    )

    detail = await repository.block_detail(block_id)
    assert detail is not None
    assert detail.title == "Обновлённый блок"
    assert detail.body == "Новый текст"
    assert detail.source_url is None
    assert detail.region_id is None

    await repository.update_block(BlockUpdateDTO(id=block_id, title="Только новое название"))

    detail = await repository.block_detail(block_id)
    assert detail is not None
    assert detail.title == "Только новое название"
    assert detail.body == "Новый текст"
    assert detail.region_id is None

    await repository.delete_block(block_id)

    assert await repository.block_detail(block_id) is None


@pytest.mark.asyncio
async def test_delete_section_cascades_blocks(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)

    section_id = await repository.create_section(SectionCreateDTO(title="Временный раздел"))
    block_id = await repository.create_block(
        BlockCreateDTO(
            menu_section_id=section_id,
            title="Временный блок",
            body="Содержимое",
        )
    )

    assert await repository.block_detail(block_id) is not None

    await repository.delete_section(section_id)

    assert await repository.get_section(section_id) is None
    assert await repository.block_detail(block_id) is None
