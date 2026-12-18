import pytest
import pytest_asyncio
from sqlalchemy import func, select

from db import Database
from db.models import (
    BlockPhoto,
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
async def test_region_blocks_only_of_this_region(seeded_db: Database) -> None:
    # Блоки без региона в список региона не попадают (см. коммит 2b1eb53).
    repository = SectionRepository(seeded_db.session_factory)

    items, total = await repository.get_by_region_blocks(1, limit=10, offset=0)

    assert total == 2
    assert {item.id for item in items} == {2, 3}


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
            section_id=2,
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
            section_id=section_id,
            title="Временный блок",
            body="Содержимое",
        )
    )

    assert await repository.block_detail(block_id) is not None

    await repository.delete_section(section_id)

    assert await repository.get_section(section_id) is None
    assert await repository.block_detail(block_id) is None


# --- вложенные блоки -------------------------------------------------------


async def _make_tree(repository: SectionRepository, section_id: int = 1) -> dict[str, int]:
    """root -> (child_a -> grandchild), child_b."""
    ids: dict[str, int] = {}
    ids["root"] = await repository.create_block(
        BlockCreateDTO(section_id=section_id, title="Корень", body="Текст корня")
    )
    ids["child_a"] = await repository.create_block(
        BlockCreateDTO(parent_block_id=ids["root"], title="Дочерний A", body="Текст A")
    )
    ids["child_b"] = await repository.create_block(
        BlockCreateDTO(parent_block_id=ids["root"], title="Дочерний B", body="Текст B")
    )
    ids["grandchild"] = await repository.create_block(
        BlockCreateDTO(
            parent_block_id=ids["child_a"],
            title="Внук",
            body="Текст внука",
            photo_tokens=["tok-1", "tok-2"],
        )
    )
    return ids


@pytest.mark.asyncio
async def test_nested_block_inherits_section_and_gets_sibling_position(
    seeded_db: Database,
) -> None:
    repository = SectionRepository(seeded_db.session_factory)
    ids = await _make_tree(repository, section_id=1)

    child_a = await repository.block_detail(ids["child_a"])
    grandchild = await repository.block_detail(ids["grandchild"])

    assert child_a is not None and grandchild is not None
    # Раздел наследуется от родителя на любой глубине.
    assert child_a.section_id == grandchild.section_id == 1
    assert child_a.parent_block_id == ids["root"]
    assert grandchild.parent_block_id == ids["child_a"]
    assert grandchild.photo_tokens == ["tok-1", "tok-2"]

    # Порядок среди «соседей»: A создан раньше B.
    children, total = await repository.child_blocks(ids["root"], limit=10, offset=0)
    assert total == 2
    assert [item.id for item in children] == [ids["child_a"], ids["child_b"]]


@pytest.mark.asyncio
async def test_section_and_region_lists_contain_only_root_blocks(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)
    ids = await _make_tree(repository, section_id=2)

    # Корень раздела «Мой регион» — региональный блок; вложенный блок тоже с регионом.
    await repository.update_block(BlockUpdateDTO(id=ids["root"], region_id=1))
    await repository.create_block(
        BlockCreateDTO(
            parent_block_id=ids["root"], title="Региональный вложенный", body="Т", region_id=1
        )
    )

    section_items, section_total = await repository.blocks(2, limit=50, offset=0)
    region_items, region_total = await repository.get_by_region_blocks(1, limit=50, offset=0)

    nested = {ids["child_a"], ids["child_b"], ids["grandchild"]}
    assert not nested & {item.id for item in section_items}
    assert not nested & {item.id for item in region_items}
    assert ids["root"] in {item.id for item in section_items}
    assert ids["root"] in {item.id for item in region_items}
    assert section_total == len(section_items)
    assert region_total == len(region_items)


@pytest.mark.asyncio
async def test_block_detail_reports_children_count(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)
    ids = await _make_tree(repository)

    assert (await repository.block_detail(ids["root"])).children_count == 2  # type: ignore[union-attr]
    assert (await repository.block_detail(ids["child_a"])).children_count == 1  # type: ignore[union-attr]
    assert (await repository.block_detail(ids["grandchild"])).children_count == 0  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_count_nested_blocks_counts_all_levels(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)
    ids = await _make_tree(repository)

    assert await repository.count_nested_blocks(ids["root"]) == 3
    assert await repository.count_nested_blocks(ids["child_a"]) == 1
    assert await repository.count_nested_blocks(ids["grandchild"]) == 0


@pytest.mark.asyncio
async def test_delete_block_cascades_to_all_descendants(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)
    ids = await _make_tree(repository)
    other = await repository.create_block(
        BlockCreateDTO(section_id=1, title="Соседний корень", body="Не должен пострадать")
    )

    await repository.delete_block(ids["child_a"])

    # Удалены сам блок и его потомок; родитель и брат остались.
    assert await repository.block_detail(ids["child_a"]) is None
    assert await repository.block_detail(ids["grandchild"]) is None
    assert await repository.block_detail(ids["root"]) is not None
    assert await repository.block_detail(ids["child_b"]) is not None
    assert await repository.block_detail(other) is not None

    # Вместе с блоками ушли их тексты и фото: «сирот» в БД не осталось.
    async with seeded_db.session_factory() as session:
        details = await session.scalar(
            select(func.count(DetailedInfoHeader.header_id)).where(
                DetailedInfoHeader.block_id.in_([ids["child_a"], ids["grandchild"]])
            )
        )
        photos = await session.scalar(
            select(func.count(BlockPhoto.photo_id)).where(
                BlockPhoto.block_id == ids["grandchild"]
            )
        )
    assert details == 0
    assert photos == 0


@pytest.mark.asyncio
async def test_delete_root_block_removes_whole_subtree(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)
    ids = await _make_tree(repository)

    await repository.delete_block(ids["root"])

    for block_id in ids.values():
        assert await repository.block_detail(block_id) is None


@pytest.mark.asyncio
async def test_delete_section_removes_nested_blocks(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)
    section_id = await repository.create_section(SectionCreateDTO(title="Временный"))
    ids = await _make_tree(repository, section_id=section_id)

    await repository.delete_section(section_id)

    for block_id in ids.values():
        assert await repository.block_detail(block_id) is None


@pytest.mark.asyncio
async def test_block_without_detail_is_visible_only_when_not_required(
    seeded_db: Database,
) -> None:
    repository = SectionRepository(seeded_db.session_factory)

    # Блок 1 из seeded_db создан без строки в detailed_info_header.
    assert await repository.block_detail(1) is None
    bare = await repository.block_detail(1, require_detail=False)

    assert bare is not None
    assert bare.title == "Общий контент"
    assert bare.body == ""


def test_create_block_requires_exactly_one_parent() -> None:
    with pytest.raises(ValueError, match="ровно одно"):
        BlockCreateDTO(title="Т", body="Б")
    with pytest.raises(ValueError, match="ровно одно"):
        BlockCreateDTO(section_id=1, parent_block_id=1, title="Т", body="Б")


@pytest.mark.asyncio
async def test_create_block_with_unknown_parent_fails(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)

    with pytest.raises(ValueError, match="Родительский блок не найден"):
        await repository.create_block(BlockCreateDTO(parent_block_id=999, title="Т", body="Б"))


@pytest.mark.asyncio
async def test_section_description_roundtrip(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)

    plain = await repository.create_section(SectionCreateDTO(title="Без описания"))
    blank = await repository.create_section(SectionCreateDTO(title="Пустое", description="   "))
    described = await repository.create_section(
        SectionCreateDTO(title="С описанием", description="  Текст раздела  ")
    )

    assert (await repository.get_section(plain)).description is None  # type: ignore[union-attr]
    assert (await repository.get_section(blank)).description is None  # type: ignore[union-attr]
    assert (await repository.get_section(described)).description == "Текст раздела"  # type: ignore[union-attr]

    # Название меняется отдельно от описания.
    await repository.update_section(SectionUpdateDTO(id=described, title="Новое название"))
    section = await repository.get_section(described)
    assert (section.title, section.description) == ("Новое название", "Текст раздела")  # type: ignore[union-attr]

    await repository.update_section(SectionUpdateDTO(id=described, description="Другой текст"))
    assert (await repository.get_section(described)).description == "Другой текст"  # type: ignore[union-attr]

    # Пустая строка снимает описание, при этом название остаётся.
    await repository.update_section(SectionUpdateDTO(id=described, description=""))
    section = await repository.get_section(described)
    assert (section.title, section.description) == ("Новое название", None)  # type: ignore[union-attr]

    # Описание попадает и в главное меню.
    await repository.update_section(SectionUpdateDTO(id=plain, description="В меню"))
    menu = {item.id: item.description for item in await repository.get_main_menu()}
    assert menu[plain] == "В меню"


@pytest.mark.asyncio
async def test_region_blocks_can_be_limited_to_one_section(seeded_db: Database) -> None:
    repository = SectionRepository(seeded_db.session_factory)

    everywhere, total_everywhere = await repository.get_by_region_blocks(None, 50, 0)
    only_section_2, total_2 = await repository.get_by_region_blocks(None, 50, 0, section_id=2)

    # Блоки без региона есть в нескольких разделах; фильтр оставляет только нужный.
    assert total_2 < total_everywhere
    assert {item.id for item in only_section_2} < {item.id for item in everywhere}
    for item in only_section_2:
        assert (await repository.block_detail(item.id, require_detail=False)).section_id == 2  # type: ignore[union-attr]

    # С регионом фильтр тоже работает: в разделе 2 только блок 3.
    in_region, _ = await repository.get_by_region_blocks(1, 50, 0, section_id=2)
    assert [item.id for item in in_region] == [3]
