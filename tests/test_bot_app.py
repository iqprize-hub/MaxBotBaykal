"""Бот работает через сервисы поверх бизнес-БД; состояние чата лежит в отдельной БД."""

import json
from types import SimpleNamespace

import pytest
import pytest_asyncio

from bot_app.application import Application
from bot_app.config import ConfigError, Settings
from bot_app.container import build_services, seed_demo
from bot_app.domain import Incoming
from bot_app.runner import UPDATE_TYPES, run_polling, run_webhook
from bot_app.storage import Store
from db import Database
from dto import (
    BlockCreateDTO,
    BlockUpdateDTO,
    ProjectCreateDTO,
    ProjectUpdateDTO,
    QuestionCreateDTO,
    SectionUpdateDTO,
)
from exceptions import (
    AdminAuthorizationFailedError,
    BlockNotFoundError,
    InvalidArgumentError,
    ProjectNotFoundError,
    SectionOperationError,
)

ADMIN, USER = 1, 2


class FakeTransport:
    def __init__(self):
        self.sent = []
        self.mids = []      # для каждой отправки — id её сообщений (фото-альбом + текст)
        self.deleted = []
        self.delete_error = None
        self._seq = iter(range(1, 10_000))

    async def send(self, target, body):
        self.sent.append((target, body))
        mids = [f"m{next(self._seq)}" for _ in [*body.get("photos", []), None]]
        self.mids.append(mids)
        return mids

    async def delete(self, mid):
        if self.delete_error:
            raise self.delete_error
        self.deleted.append(mid)

    def mids_of(self, body):
        """id сообщений, которыми был отправлен именно этот экран."""
        return next(m for (_, b), m in zip(self.sent, self.mids, strict=True) if b is body)

    def to(self, target):
        return [body for t, body in self.sent if t == target]


@pytest_asyncio.fixture
async def env():
    business = Database(":memory:", schema_path="schema.sql")
    await business.init_schema()
    await seed_demo(business)
    services = await build_services(business, frozenset({ADMIN}))
    store = Store(":memory:")
    transport = FakeTransport()
    app = Application(services, store, transport)
    app.DELETE_INTERVAL = 0
    counter = iter(range(10_000))

    async def say(uid, text="", callback="", photos=(), source=None, source_mid=""):
        """source — экран (тело сообщения), на кнопку которого «нажали»."""
        event = Incoming(
            uid, f"e{next(counter)}", text=text, callback=callback, photos=list(photos),
            source_mid=transport.mids_of(source)[-1] if source else source_mid,
        )
        await app.handle(event)
        await app.drain()

    try:
        yield SimpleNamespace(
            app=app, services=services, store=store, transport=transport, say=say, db=business
        )
    finally:
        store.close()
        await business.close()


def buttons(body):
    return [(b["text"], b["callback"]) for row in body["buttons"] for b in row if "callback" in b]


def find(body, label):
    return next(cb for text, cb in buttons(body) if text == label)


@pytest.mark.asyncio
async def test_start_greets_and_menu_comes_from_business_db(env):
    await env.say(USER, "/start")
    assert "Ай! Байкальская деревня" in env.transport.to(USER)[-1]["text"]
    assert [t for t, _ in buttons(env.transport.to(USER)[-1])] == ["В меню"]

    await env.say(USER, "/menu")
    labels = [text for text, _ in buttons(env.transport.to(USER)[-1])]
    assert labels == [
        "О проекте",
        "Лучшие практики",
        "Возможности в моём регионе",
        "Задать вопрос",
    ]


@pytest.mark.asyncio
async def test_block_is_read_through_menu_service(env):
    await env.say(USER, callback="section:1")
    await env.say(USER, callback=find(env.transport.to(USER)[-1], "Что здесь можно сделать"))
    assert "демонстрационное" in env.transport.to(USER)[-1]["text"]


@pytest.mark.asyncio
async def test_question_flow_end_to_end(env):
    await env.say(USER, callback="section:4")
    await env.say(USER, "Грант")
    await env.say(USER, "Как получить грант?")
    await env.say(USER, callback=find(env.transport.to(USER)[-1], "Пропустить"))
    await env.say(USER, callback=find(env.transport.to(USER)[-1], "Пропустить"))
    await env.say(USER, callback=find(env.transport.to(USER)[-1], "Отправить вопрос"))

    questions = await env.services.questions.unanswered_questions(ADMIN)
    assert [q.title for q in questions.items] == ["Грант"]

    notice = env.transport.to(ADMIN)[-1]
    await env.say(ADMIN, callback=find(notice, "Ответить"))
    await env.say(ADMIN, "Подайте заявку до пятницы")

    # Сначала предпросмотр: пока админ не подтвердил, ответ не сохранён и не отправлен.
    preview = env.transport.to(ADMIN)[-1]
    assert "Подайте заявку" in preview["text"]
    assert not (await env.services.questions.get_question(questions.items[0].id)).answered

    await env.say(ADMIN, callback=find(preview, "✅ Сохранить и отправить"))

    assert (await env.services.questions.get_question(questions.items[0].id)).answered
    assert "Подайте заявку" in env.transport.to(USER)[-1]["text"]


@pytest.mark.asyncio
async def test_project_submit_and_moderation(env):
    await env.say(USER, callback="section:2")
    await env.say(USER, callback="newproject")
    await env.say(USER, "Чистая река")
    await env.say(USER, "Убираем берег")
    await env.say(USER, callback=find(env.transport.to(USER)[-1], "Пропустить"))
    for _ in range(4):  # регион, форма, направление, стадия
        last = env.transport.to(USER)[-1]
        await env.say(USER, callback=buttons(last)[0][1])
    await env.say(USER, callback=find(env.transport.to(USER)[-1], "Готово"))
    await env.say(USER, callback=find(env.transport.to(USER)[-1], "Отправить проект"))

    pending = await env.services.projects.pending_projects(ADMIN)
    assert [p.title for p in pending.items] == ["Чистая река"]
    pid = pending.items[0].id

    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "Открыть проект"))
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "Одобрить"))
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "Да, одобрить"))

    assert (await env.services.projects.get(pid)).moderation_status == "approved"
    assert "Одобрен" in env.transport.to(USER)[-1]["text"]


@pytest.mark.asyncio
async def test_non_admin_cannot_use_admin_cabinet(env):
    await env.say(USER, "/admin")
    assert "только для администраторов" in env.transport.to(USER)[-1]["text"]


@pytest.mark.asyncio
async def test_admin_edit_updates_business_db(env):
    await env.say(ADMIN, "/admin")
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "Редактировать информацию"))
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "О проекте"))
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "Что здесь можно сделать"))
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "Изменить заголовок"))
    await env.say(ADMIN, "Новый заголовок")
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "Сохранить"))

    assert (await env.services.menu.block_detail(1)).title == "Новый заголовок"


@pytest.mark.asyncio
async def test_block_photos_are_stored_as_tokens_in_business_db(env):
    await env.say(ADMIN, "/admin")
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "Редактировать информацию"))
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "О проекте"))
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "Что здесь можно сделать"))

    labels = [text for text, _ in buttons(env.transport.to(ADMIN)[-1])]
    assert "Изменить кнопки" not in labels and "Заменить файлы" not in labels

    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "Заменить фото"))
    await env.say(ADMIN, photos=["tok-a", "tok-b"])
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "Сохранить"))

    assert (await env.services.menu.block_detail(1)).photo_tokens == ["tok-a", "tok-b"]

    # пользователь видит блок вместе с фото; дальше кнопок-блоков нет
    await env.say(USER, callback="block:1")
    view = env.transport.to(USER)[-1]
    assert view["photos"] == ["tok-a", "tok-b"]
    assert all(cb in {"home", "back:section:1"} for _, cb in buttons(view))

    # убрать фото
    await env.say(ADMIN, "/admin")
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "Редактировать информацию"))
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "О проекте"))
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "Что здесь можно сделать"))
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "Убрать фото"))
    await env.say(ADMIN, callback=find(env.transport.to(ADMIN)[-1], "Сохранить"))
    assert (await env.services.menu.block_detail(1)).photo_tokens == []


@pytest.mark.asyncio
async def test_menu_service_creates_and_updates_block_photos(env):
    block_id = await env.services.menu.create_block(
        ADMIN,
        BlockCreateDTO(section_id=1, title="Т", body="Б", photo_tokens=["x", "y", "z"]),
    )
    assert (await env.services.menu.block_detail(block_id)).photo_tokens == ["x", "y", "z"]
    await env.services.menu.update_block(ADMIN, BlockUpdateDTO(id=block_id, title="Т2"))
    detail = await env.services.menu.block_detail(block_id)
    assert (detail.title, detail.photo_tokens) == ("Т2", ["x", "y", "z"])  # фото не тронуты
    await env.services.menu.update_block(ADMIN, BlockUpdateDTO(id=block_id, photo_tokens=["q"]))
    assert (await env.services.menu.block_detail(block_id)).photo_tokens == ["q"]


@pytest.mark.asyncio
async def test_failed_service_call_releases_claim_and_allows_retry(env, monkeypatch):
    qid = await env.services.questions.ask(QuestionCreateDTO(user_id=USER, title="T", text="X"))
    await env.say(ADMIN, callback=f"inbox:a:answer:{qid}")

    real = env.services.questions.answer

    async def boom(*args):
        raise RuntimeError("db down")

    await env.say(ADMIN, "Ответ")
    save = find(env.transport.to(ADMIN)[-1], "✅ Сохранить и отправить")

    monkeypatch.setattr(env.services.questions, "answer", boom)
    await env.say(ADMIN, callback=save)
    assert "Не удалось завершить действие" in env.transport.to(ADMIN)[-1]["text"]

    # Блокировка снята, сессия цела: та же кнопка подтверждения работает повторно.
    monkeypatch.setattr(env.services.questions, "answer", real)
    await env.say(ADMIN, callback=save)
    assert (await env.services.questions.get_question(qid)).answered


# --- вложенные блоки ------------------------------------------------------

ADD_NESTED = "➕ Добавить вложенный раздел ➕"
DELETE_BLOCK = "⚠️ Удалить блок ⚠️"


def last(env, uid):
    return env.transport.to(uid)[-1]


async def open_block_editor(env, block_label="Что здесь можно сделать"):
    """Админ: кабинет -> Редактировать информацию -> О проекте -> блок."""
    await env.say(ADMIN, "/admin")
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Редактировать информацию"))
    await env.say(ADMIN, callback=find(last(env, ADMIN), "О проекте"))
    await env.say(ADMIN, callback=find(last(env, ADMIN), block_label))


@pytest.mark.asyncio
async def test_admin_adds_nested_section_to_menu_section(env):
    await env.say(ADMIN, "/admin")
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Редактировать информацию"))
    await env.say(ADMIN, callback=find(last(env, ADMIN), "О проекте"))
    await env.say(ADMIN, callback=find(last(env, ADMIN), ADD_NESTED))
    await env.say(ADMIN, "Новый раздел")
    await env.say(ADMIN, "Описание нового раздела")

    preview = last(env, ADMIN)
    assert "Новый раздел" in preview["text"] and "Описание нового раздела" in preview["text"]
    # до подтверждения в БД ничего нет
    assert [b.title for b in (await env.services.menu.section_blocks(1)).items] == [
        "Что здесь можно сделать"
    ]

    await env.say(ADMIN, callback=find(preview, "✅ Создать раздел"))

    blocks = (await env.services.menu.section_blocks(1)).items
    assert [b.title for b in blocks] == ["Что здесь можно сделать", "Новый раздел"]
    created = await env.services.menu.block_detail(blocks[1].id)
    assert created.body == "Описание нового раздела"
    assert created.parent_block_id is None and created.section_id == 1


@pytest.mark.asyncio
async def test_admin_adds_nested_section_to_block_and_user_navigates(env):
    await open_block_editor(env)
    await env.say(ADMIN, callback=find(last(env, ADMIN), ADD_NESTED))
    await env.say(ADMIN, "Вложенный")
    await env.say(ADMIN, "Текст вложенного")
    await env.say(ADMIN, callback=find(last(env, ADMIN), "✅ Создать раздел"))

    children = (await env.services.menu.child_blocks(1)).items
    assert [c.title for c in children] == ["Вложенный"]
    child_id = children[0].id
    child = await env.services.menu.block_detail(child_id)
    assert (child.parent_block_id, child.section_id) == (1, 1)

    # Администратор видит вложенный раздел в редакторе родителя.
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Открыть раздел"))
    await env.say(ADMIN, callback=find(last(env, ADMIN), "← Назад"))
    # «Назад» из вложенного блока ведёт к списку соседей, то есть к детям блока 1
    assert "Вложенный" in [t for t, _ in buttons(last(env, ADMIN))]

    # Пользователь: блок 1 показывает кнопку вложенного раздела.
    await env.say(USER, callback="block:1")
    view = last(env, USER)
    assert find(view, "Вложенный") == f"block:{child_id}"

    await env.say(USER, callback=find(view, "Вложенный"))
    child_view = last(env, USER)
    assert "Текст вложенного" in child_view["text"]
    # из вложенного блока «Назад» возвращает к родителю
    assert find(child_view, "← Назад") == "back:block:1"


@pytest.mark.asyncio
async def test_back_from_root_block_leads_to_section_or_region(env):
    await env.say(USER, callback="block:1")
    assert find(last(env, USER), "← Назад") == "back:section:1"

    region_block = await env.services.menu.create_block(
        ADMIN, BlockCreateDTO(section_id=3, title="Грант", body="Текст", region_id=1)
    )
    await env.say(USER, callback=f"block:{region_block}")
    assert find(last(env, USER), "← Назад") == "back:region:1:0"


@pytest.mark.asyncio
async def test_user_sees_paginated_nested_blocks(env):
    for number in range(10):
        await env.services.menu.create_block(
            ADMIN, BlockCreateDTO(parent_block_id=1, title=f"Вложенный {number}", body="Т")
        )

    await env.say(USER, callback="block:1")
    first = [t for t, _ in buttons(last(env, USER))]
    assert first.count("Дальше →") == 1
    assert sum(t.startswith("Вложенный") for t in first) == 8  # PAGE_SIZE

    await env.say(USER, callback=find(last(env, USER), "Дальше →"))
    second = last(env, USER)
    assert find(second, "Вложенный 8") and find(second, "Вложенный 9")
    assert "Дальше →" not in [t for t, _ in buttons(second)]
    assert find(second, "← Назад") == "back:block:1"


@pytest.mark.asyncio
async def test_admin_deletes_block_with_all_nested(env):
    child = await env.services.menu.create_block(
        ADMIN, BlockCreateDTO(parent_block_id=1, title="Ребёнок", body="Т")
    )
    grandchild = await env.services.menu.create_block(
        ADMIN, BlockCreateDTO(parent_block_id=child, title="Внук", body="Т")
    )

    await open_block_editor(env)
    await env.say(ADMIN, callback=find(last(env, ADMIN), DELETE_BLOCK))

    confirm = last(env, ADMIN)
    assert "Что здесь можно сделать" in confirm["text"]
    assert "вложенные разделы: 2" in confirm["text"]
    # пока не подтверждено — всё на месте
    assert await env.services.menu.block_detail(1)

    await env.say(ADMIN, callback=find(confirm, "Да, удалить"))

    for block_id in (1, child, grandchild):
        with pytest.raises(BlockNotFoundError):
            await env.services.menu.block_detail(block_id)
    assert "удалён" in last(env, ADMIN)["text"]

    # Пользователь больше не видит блок в разделе.
    assert (await env.services.menu.section_blocks(1)).items == []


@pytest.mark.asyncio
async def test_admin_can_cancel_block_deletion(env):
    await open_block_editor(env)
    await env.say(ADMIN, callback=find(last(env, ADMIN), DELETE_BLOCK))
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Отменить"))

    assert (await env.services.menu.block_detail(1)).title == "Что здесь можно сделать"


@pytest.mark.asyncio
async def test_cancel_while_creating_nested_block_creates_nothing(env):
    await open_block_editor(env)
    await env.say(ADMIN, callback=find(last(env, ADMIN), ADD_NESTED))
    await env.say(ADMIN, "Черновик")
    await env.say(ADMIN, "/cancel")
    await env.say(ADMIN, "Это уже не описание")

    assert (await env.services.menu.child_blocks(1)).items == []


@pytest.mark.asyncio
async def test_new_block_input_is_validated(env):
    await open_block_editor(env)
    await env.say(ADMIN, callback=find(last(env, ADMIN), ADD_NESTED))

    await env.say(ADMIN, "")                       # пусто
    assert "от 1 до 200" in last(env, ADMIN)["text"]
    await env.say(ADMIN, "x" * 201)                # слишком длинное название
    assert "от 1 до 200" in last(env, ADMIN)["text"]
    await env.say(ADMIN, "Нормальное название")
    await env.say(ADMIN, "y" * 3501)               # слишком длинное описание
    assert "от 1 до 3500" in last(env, ADMIN)["text"]
    assert (await env.services.menu.child_blocks(1)).items == []


@pytest.mark.asyncio
async def test_non_admin_cannot_add_or_delete_blocks_via_callbacks(env):
    for callback in ("a:add_nested_block:1|x", "a:delete_block:1|x", "a:save_new_block|x"):
        await env.say(USER, callback=callback)
        assert "только для администраторов" in last(env, USER)["text"]
    assert (await env.services.menu.block_detail(1)).title == "Что здесь можно сделать"


@pytest.mark.asyncio
async def test_nested_block_service_rules(env):
    menu = env.services.menu
    data = {"title": "Т", "body": "Б"}

    with pytest.raises(AdminAuthorizationFailedError):
        await menu.create_block(USER, BlockCreateDTO(parent_block_id=1, **data))
    with pytest.raises(AdminAuthorizationFailedError):
        await menu.delete_block(USER, 1)
    with pytest.raises(BlockNotFoundError):
        await menu.create_block(ADMIN, BlockCreateDTO(parent_block_id=999, **data))
    with pytest.raises(BlockNotFoundError):
        await menu.delete_block(ADMIN, 999)
    with pytest.raises(BlockNotFoundError):
        await menu.child_blocks(999)
    # раздел «Задать вопрос» блоков не содержит
    with pytest.raises(SectionOperationError):
        await menu.create_block(ADMIN, BlockCreateDTO(section_id=4, **data))
    with pytest.raises(InvalidArgumentError):
        await menu.child_blocks(1, page=-1)


@pytest.mark.asyncio
async def test_block_without_text_can_still_be_opened_and_deleted_by_admin(env):
    # Блок без строки detailed_info_header (такие встречаются в реальных БД).
    from db.models import InfoHeaderBlock

    async with env.db.session_factory() as session:
        block = InfoHeaderBlock(header="Без текста", section_id=1, position=5)
        session.add(block)
        await session.commit()
        block_id = block.block_id

    with pytest.raises(BlockNotFoundError):
        await env.services.menu.block_detail(block_id)  # пользователь его не видит
    assert (await env.services.menu.block_for_edit(ADMIN, block_id)).title == "Без текста"

    await env.services.menu.delete_block(ADMIN, block_id)
    with pytest.raises(BlockNotFoundError):
        await env.services.menu.block_for_edit(ADMIN, block_id)


# --- описание разделов меню ----------------------------------------------

EDIT_DESC = "📝 Изменить описание 📝"
CLEAR_DESC = "🗑 Убрать описание 🗑"


async def open_section_editor(env, label="О проекте"):
    """Админ: кабинет -> Редактировать информацию -> раздел меню."""
    await env.say(ADMIN, "/admin")
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Редактировать информацию"))
    await env.say(ADMIN, callback=find(last(env, ADMIN), label))


async def section_description(env, section_id):
    menu = await env.services.menu.main_menu()
    return next(x.description for x in menu if x.id == section_id)


@pytest.mark.asyncio
async def test_admin_sets_and_clears_section_description(env):
    await open_section_editor(env)
    assert CLEAR_DESC not in [t for t, _ in buttons(last(env, ADMIN))]   # пока убирать нечего

    await env.say(ADMIN, callback=find(last(env, ADMIN), EDIT_DESC))
    await env.say(ADMIN, "Здесь собрана вся информация о программе.")
    preview = last(env, ADMIN)
    assert "Здесь собрана" in preview["text"]
    assert await section_description(env, 1) is None   # до подтверждения не сохранено

    await env.say(ADMIN, callback=find(preview, "Сохранить"))
    assert await section_description(env, 1) == "Здесь собрана вся информация о программе."

    # Пользователь видит описание вместо стандартной подписи, материалы остаются.
    await env.say(USER, callback="section:1")
    view = last(env, USER)
    assert view["text"] == "Здесь собрана вся информация о программе."
    assert find(view, "Что здесь можно сделать") == "block:1"

    # Админ видит описание в редакторе и может его убрать.
    await open_section_editor(env)
    editor = last(env, ADMIN)
    assert "Здесь собрана" in editor["text"]
    await env.say(ADMIN, callback=find(editor, CLEAR_DESC))
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Сохранить"))

    assert await section_description(env, 1) is None
    await env.say(USER, callback="section:1")
    assert last(env, USER)["text"] == "📚 Выберите материал"


@pytest.mark.asyncio
async def test_section_description_is_shown_without_materials(env):
    await env.services.menu.update_section(
        ADMIN, SectionUpdateDTO(id=1, description="Скоро здесь появятся материалы.")
    )
    await env.services.menu.delete_block(ADMIN, 1)

    await env.say(USER, callback="section:1")

    assert last(env, USER)["text"] == "Скоро здесь появятся материалы.\n\nМатериалов пока нет."


@pytest.mark.asyncio
async def test_my_region_section_description_replaces_region_prompt(env):
    await open_section_editor(env, "Возможности в моём регионе")
    await env.say(ADMIN, callback=find(last(env, ADMIN), EDIT_DESC))
    await env.say(ADMIN, "Выберите свой регион, чтобы увидеть местные возможности.")
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Сохранить"))

    await env.say(USER, callback="section:3")

    assert last(env, USER)["text"] == "Выберите свой регион, чтобы увидеть местные возможности."
    # у обычного раздела текст остался стандартным
    await env.say(USER, callback="section:1")
    assert last(env, USER)["text"] == "📚 Выберите материал"


@pytest.mark.asyncio
async def test_admin_creates_section_with_and_without_description(env):
    async def start_creating(title):
        await env.say(ADMIN, "/admin")
        await env.say(ADMIN, callback=find(last(env, ADMIN), "Редактировать информацию"))
        await env.say(ADMIN, callback=find(last(env, ADMIN), "➕ Добавить раздел меню ➕"))
        await env.say(ADMIN, title)

    await start_creating("Новости")
    ask = last(env, ADMIN)
    assert "описание" in ask["text"].lower() and find(ask, "Пропустить")
    await env.say(ADMIN, "Свежие новости программы.")
    preview = last(env, ADMIN)
    assert "Новости" in preview["text"] and "Свежие новости" in preview["text"]
    await env.say(ADMIN, callback=find(preview, "✅ Сохранить новый раздел меню"))

    await start_creating("Контакты")
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Пропустить"))
    preview = last(env, ADMIN)
    assert "Описание" not in preview["text"]
    await env.say(ADMIN, callback=find(preview, "✅ Сохранить новый раздел меню"))

    menu = {x.title: x.description for x in await env.services.menu.main_menu()}
    assert menu["Новости"] == "Свежие новости программы."
    assert menu["Контакты"] is None


@pytest.mark.asyncio
async def test_new_section_description_is_validated(env):
    await env.say(ADMIN, "/admin")
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Редактировать информацию"))
    await env.say(ADMIN, callback=find(last(env, ADMIN), "➕ Добавить раздел меню ➕"))
    await env.say(ADMIN, "Раздел")

    await env.say(ADMIN, "x" * 3501)

    assert "от 1 до 3500" in last(env, ADMIN)["text"]
    assert find(last(env, ADMIN), "Пропустить")   # можно продолжить без описания


@pytest.mark.asyncio
async def test_description_rules_for_system_sections(env):
    menu = env.services.menu
    await menu.update_section(ADMIN, SectionUpdateDTO(id=1, description="Обычный"))
    await menu.update_section(ADMIN, SectionUpdateDTO(id=3, description="Региональный"))
    with pytest.raises(SectionOperationError):      # «Лучшие практики»
        await menu.update_section(ADMIN, SectionUpdateDTO(id=2, description="Нельзя"))
    with pytest.raises(SectionOperationError):      # «Задать вопрос»
        await menu.update_section(ADMIN, SectionUpdateDTO(id=4, description="Нельзя"))
    with pytest.raises(SectionOperationError):      # название системных защищено
        await menu.update_section(ADMIN, SectionUpdateDTO(id=3, title="Переименован"))
    with pytest.raises(AdminAuthorizationFailedError):
        await menu.update_section(USER, SectionUpdateDTO(id=1, description="Чужой"))

    assert await section_description(env, 1) == "Обычный"
    assert await section_description(env, 2) is None

    # И через интерфейс: кнопка для системного раздела отклоняется.
    await env.say(ADMIN, "/admin")
    nonce = env.store.session(ADMIN)["nonce"]
    await env.say(ADMIN, callback=f"a:edit_section_description:2|{nonce}")
    assert "нельзя изменить описание" in last(env, ADMIN)["text"]


# --- удаление экрана при «← Назад» -----------------------------------------


async def child_with_album(env):
    """Блок 1 -> вложенный блок с двумя фото (экран из трёх сообщений: 2 фото + текст)."""
    child = await env.services.menu.create_block(
        ADMIN, BlockCreateDTO(parent_block_id=1, title="С альбомом", body="Текст вложенного")
    )
    await env.services.menu.update_block(ADMIN, BlockUpdateDTO(id=child, photo_tokens=["t1", "t2"]))
    return child


@pytest.mark.asyncio
async def test_back_deletes_the_screen_being_left_including_album(env):
    await child_with_album(env)
    await env.say(USER, callback="block:1")
    parent = last(env, USER)
    await env.say(USER, callback=find(parent, "С альбомом"))
    child_screen = last(env, USER)
    child_mids = env.transport.mids_of(child_screen)
    assert len(child_mids) == 3   # два фото и текст

    await env.say(USER, callback=find(child_screen, "← Назад"), source=child_screen)

    assert env.transport.deleted == child_mids
    shown = last(env, USER)
    assert "демонстрационное" in shown["text"]       # показан родительский блок
    # новый экран записан и сам может быть удалён при следующем «Назад»
    assert env.store.screen_messages(USER, env.transport.mids_of(shown)[-1])
    # удалённые сообщения забыты
    assert env.store.screen_messages(USER, child_mids[0]) == []


@pytest.mark.asyncio
async def test_forward_navigation_and_menu_button_do_not_delete_messages(env):
    await child_with_album(env)
    await env.say(USER, callback="block:1")
    parent = last(env, USER)

    await env.say(USER, callback=find(parent, "С альбомом"), source=parent)   # вперёд
    child_screen = last(env, USER)
    await env.say(USER, callback=find(child_screen, "В меню"), source=child_screen)

    assert env.transport.deleted == []


@pytest.mark.asyncio
async def test_failed_delete_does_not_break_navigation(env):
    await child_with_album(env)
    await env.say(USER, callback="block:1")
    await env.say(USER, callback=find(last(env, USER), "С альбомом"))
    child_screen = last(env, USER)
    env.transport.delete_error = RuntimeError("message is too old")

    await env.say(USER, callback=find(child_screen, "← Назад"), source=child_screen)

    assert "демонстрационное" in last(env, USER)["text"]
    assert env.transport.deleted == []


@pytest.mark.asyncio
async def test_back_with_unknown_message_deletes_only_that_message(env):
    # Экран отправлен до обновления бота: его сообщения не записаны в screen_messages.
    await env.say(USER, callback="back:section:1", source_mid="legacy-mid")

    assert env.transport.deleted == ["legacy-mid"]
    assert last(env, USER)["text"] == "📚 Выберите материал"


@pytest.mark.asyncio
async def test_back_does_not_delete_when_navigation_failed(env):
    await env.say(USER, callback="block:1")
    screen = last(env, USER)

    await env.say(USER, callback="back:block:999", source=screen)

    assert "Не удалось найти" in last(env, USER)["text"]
    assert env.transport.deleted == []


@pytest.mark.asyncio
async def test_admin_back_button_deletes_screen_too(env):
    await open_block_editor(env)
    editor = last(env, ADMIN)

    await env.say(ADMIN, callback=find(editor, "← Назад"), source=editor)

    assert env.transport.deleted == env.transport.mids_of(editor)
    assert "Выберите материал для редактирования" in last(env, ADMIN)["text"]


@pytest.mark.asyncio
async def test_back_does_not_touch_other_users_messages(env):
    await env.say(ADMIN, callback="block:1")
    admin_screen = last(env, ADMIN)
    await env.say(USER, callback="block:1")
    user_screen = last(env, USER)

    await env.say(USER, callback=find(user_screen, "← Назад"), source=user_screen)

    assert env.transport.deleted == env.transport.mids_of(user_screen)
    assert set(env.transport.mids_of(admin_screen)).isdisjoint(env.transport.deleted)


@pytest.mark.asyncio
async def test_delivery_queue_does_not_keep_sent_messages(env):
    await env.say(USER, "/menu")
    await env.say(USER, callback="section:1")
    await env.say(USER, callback="block:1")

    assert env.store.delivery_counts() == {}      # всё отправлено и из очереди удалено
    assert len(env.transport.to(USER)) == 3


# --- кнопка «Отмена» вместо /cancel ----------------------------------------

ADMIN_MENU = "🛠 Кабинет администратора"


async def add_region(env, name):
    from db.models import Region

    async with env.db.session_factory() as session:
        region = Region(region_name=name)
        session.add(region)
        await session.commit()
        return region.region_id


async def start_admin_flow(env, name):
    """Приводит админа к экрану с запросом ввода. Возвращает его (тело сообщения)."""
    if name == "create_section_title":
        await env.say(ADMIN, "/admin")
        await env.say(ADMIN, callback=find(last(env, ADMIN), "Редактировать информацию"))
        await env.say(ADMIN, callback=find(last(env, ADMIN), "➕ Добавить раздел меню ➕"))
    elif name == "create_section_description":
        await start_admin_flow(env, "create_section_title")
        await env.say(ADMIN, "Новости")
    elif name == "edit_section_title":
        await open_section_editor(env)
        await env.say(ADMIN, callback=find(last(env, ADMIN), "✏️ Редактировать название раздела ✏️"))
    elif name == "edit_section_description":
        await open_section_editor(env)
        await env.say(ADMIN, callback=find(last(env, ADMIN), EDIT_DESC))
    elif name == "new_block_title":
        await open_section_editor(env)
        await env.say(ADMIN, callback=find(last(env, ADMIN), ADD_NESTED))
    elif name == "new_block_body":
        await start_admin_flow(env, "new_block_title")
        await env.say(ADMIN, "Заголовок")
    elif name == "edit_block_text":
        await open_block_editor(env)
        await env.say(ADMIN, callback=find(last(env, ADMIN), "Изменить текст"))
    elif name == "answer_question":
        await env.say(USER, callback="section:4")
        await env.say(USER, "Грант")
        await env.say(USER, "Как получить грант?")
        await env.say(USER, callback=find(last(env, USER), "Пропустить"))
        await env.say(USER, callback=find(last(env, USER), "Пропустить"))
        await env.say(USER, callback=find(last(env, USER), "Отправить вопрос"))
        await env.say(ADMIN, callback=find(last(env, ADMIN), "Ответить"))
    else:
        raise AssertionError(name)
    return last(env, ADMIN)


ADMIN_FLOWS = [
    "create_section_title",
    "create_section_description",
    "edit_section_title",
    "edit_section_description",
    "new_block_title",
    "new_block_body",
    "edit_block_text",
    "answer_question",
]


@pytest.mark.asyncio
@pytest.mark.parametrize("flow", ADMIN_FLOWS)
async def test_admin_prompt_has_cancel_button_that_opens_admin_menu(env, flow):
    prompt = await start_admin_flow(env, flow)

    assert find(prompt, "Отмена") == "cancel"
    assert "/cancel" not in prompt["text"]

    await env.say(ADMIN, callback=find(prompt, "Отмена"))

    assert last(env, ADMIN)["text"].startswith(ADMIN_MENU)
    assert env.store.session(ADMIN)["phase"] == "admin"


@pytest.mark.asyncio
@pytest.mark.parametrize("flow", ADMIN_FLOWS)
async def test_typed_cancel_command_opens_admin_menu_for_admin(env, flow):
    await start_admin_flow(env, flow)

    await env.say(ADMIN, "/cancel")

    assert last(env, ADMIN)["text"].startswith(ADMIN_MENU)
    # введённая после отмены строка ничего не создаёт и не отвечает на вопрос
    await env.say(ADMIN, "Случайный текст")
    if flow == "answer_question":      # вопрос так и остался без ответа
        assert (await env.services.questions.unanswered_questions(ADMIN)).items
    assert [x.title for x in await env.services.menu.main_menu()] == [
        "О проекте", "Лучшие практики", "Возможности в моём регионе", "Задать вопрос",
    ]


@pytest.mark.asyncio
async def test_validation_errors_also_offer_cancel(env):
    await start_admin_flow(env, "create_section_title")

    await env.say(ADMIN, "x" * 201)

    assert find(last(env, ADMIN), "Отмена") == "cancel"
    assert "/cancel" not in last(env, ADMIN)["text"]


@pytest.mark.asyncio
async def test_cancel_button_on_an_old_prompt_still_works(env):
    old_prompt = await start_admin_flow(env, "create_section_description")
    await env.say(ADMIN, "Описание")          # сессия сменилась, nonce старого сообщения устарел

    await env.say(ADMIN, callback=find(old_prompt, "Отмена"))

    assert last(env, ADMIN)["text"].startswith(ADMIN_MENU)


@pytest.mark.asyncio
async def test_user_forms_have_cancel_button_that_opens_main_menu(env):
    await env.say(USER, callback="section:4")
    assert find(last(env, USER), "Отмена") == "cancel"
    assert "/cancel" not in last(env, USER)["text"]
    await env.say(USER, callback=find(last(env, USER), "Отмена"))
    assert last(env, USER)["text"].startswith("Выбери раздел")
    assert env.store.session(USER)["phase"] == ""

    # анкета проекта: каждый шаг, включая выбор из списка и фото, даёт отмену
    await env.say(USER, callback="newproject")
    for answer in ("Чистая река", "Убираем берег"):
        assert find(last(env, USER), "Отмена") == "cancel"
        await env.say(USER, answer)
    await env.say(USER, callback=find(last(env, USER), "Пропустить"))
    assert "Выберите регион" in last(env, USER)["text"]
    assert find(last(env, USER), "Отмена") == "cancel"

    await env.say(USER, "/cancel")
    assert last(env, USER)["text"].startswith("Выбери раздел")
    assert env.store.session(USER)["phase"] == ""


@pytest.mark.asyncio
async def test_no_message_mentions_slash_cancel(env):
    for flow in ADMIN_FLOWS:
        await start_admin_flow(env, flow)
    await env.say(USER, "/help")
    await env.say(USER, callback="newproject")
    await env.say(USER, "Название")

    texts = [body["text"] for _, body in env.transport.sent]
    assert not [t for t in texts if "/cancel" in t]


# --- «Возможности в моём регионе»: сначала выбор региона ------------------------

REGION_SECTION = "Возможности в моём регионе"


async def open_region_editor(env):
    await open_section_editor(env, REGION_SECTION)
    return last(env, ADMIN)


@pytest.mark.asyncio
async def test_region_section_editor_asks_for_region_first(env):
    buryatia = await add_region(env, "Республика Бурятия")
    menu = env.services.menu
    for region_id, title in ((1, "Грант Забайкалья"), (buryatia, "Грант Бурятии")):
        await menu.create_block(
            ADMIN, BlockCreateDTO(section_id=3, region_id=region_id, title=title, body="Т")
        )

    picker = await open_region_editor(env)

    labels = [t for t, _ in buttons(picker)]
    assert "Выберите регион" in picker["text"]
    assert {"Забайкальский край", "Республика Бурятия", EDIT_DESC} <= set(labels)
    # материалы показываются только после выбора региона
    assert "Грант Забайкалья" not in labels and "Грант Бурятии" not in labels
    assert "Без региона (не видны пользователям)" not in labels

    await env.say(ADMIN, callback=find(picker, "Республика Бурятия"))
    region_list = last(env, ADMIN)
    labels = [t for t, _ in buttons(region_list)]
    assert "Республика Бурятия" in region_list["text"]
    assert "Грант Бурятии" in labels and "Грант Забайкалья" not in labels
    assert ADD_NESTED in labels

    await env.say(ADMIN, callback=find(region_list, "← Назад"))
    assert "Выберите регион" in last(env, ADMIN)["text"]


@pytest.mark.asyncio
async def test_admin_adds_section_to_chosen_region(env):
    await add_region(env, "Республика Бурятия")
    picker = await open_region_editor(env)
    await env.say(ADMIN, callback=find(picker, "Республика Бурятия"))
    await env.say(ADMIN, callback=find(last(env, ADMIN), ADD_NESTED))
    assert "Республика Бурятия" in last(env, ADMIN)["text"]
    assert find(last(env, ADMIN), "Отмена") == "cancel"
    await env.say(ADMIN, "Грант для сёл")
    await env.say(ADMIN, "Условия гранта")
    await env.say(ADMIN, callback=find(last(env, ADMIN), "✅ Создать раздел"))

    created = (await env.services.menu.region_blocks(2)).items
    assert [b.title for b in created] == ["Грант для сёл"]
    detail = await env.services.menu.block_detail(created[0].id)
    assert (detail.region_id, detail.section_id, detail.parent_block_id) == (2, 3, None)
    assert (await env.services.menu.region_blocks(1)).items == []

    # «К списку» ведёт в список именно этого региона
    await env.say(ADMIN, callback=find(last(env, ADMIN), "К списку"))
    assert "Республика Бурятия" in last(env, ADMIN)["text"]
    assert "Грант для сёл" in [t for t, _ in buttons(last(env, ADMIN))]

    # пользователь видит новый материал в своём регионе
    await env.say(USER, callback="region:2:0")
    assert "Грант для сёл" in [t for t, _ in buttons(last(env, USER))]


@pytest.mark.asyncio
async def test_region_block_editor_leads_back_to_its_region(env):
    block = await env.services.menu.create_block(
        ADMIN, BlockCreateDTO(section_id=3, region_id=1, title="Грант", body="Т")
    )
    picker = await open_region_editor(env)
    await env.say(ADMIN, callback=find(picker, "Забайкальский край"))
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Грант"))
    editor = last(env, ADMIN)

    await env.say(ADMIN, callback=find(editor, "← Назад"))
    assert "Забайкальский край" in last(env, ADMIN)["text"]

    # удаление: «К списку» тоже возвращает в регион
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Грант"))
    await env.say(ADMIN, callback=find(last(env, ADMIN), DELETE_BLOCK))
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Да, удалить"))
    await env.say(ADMIN, callback=find(last(env, ADMIN), "К списку"))

    assert "Забайкальский край" in last(env, ADMIN)["text"]
    assert "Материалов пока нет" in last(env, ADMIN)["text"]
    with pytest.raises(BlockNotFoundError):
        await env.services.menu.block_detail(block)


@pytest.mark.asyncio
async def test_blocks_without_region_are_listed_only_when_they_exist(env):
    picker = await open_region_editor(env)
    assert "Без региона (не видны пользователям)" not in [t for t, _ in buttons(picker)]

    orphan = await env.services.menu.create_block(
        ADMIN, BlockCreateDTO(section_id=3, title="Забытый материал", body="Т")
    )
    picker = await open_region_editor(env)
    await env.say(ADMIN, callback=find(picker, "Без региона (не видны пользователям)"))

    orphans = last(env, ADMIN)
    assert "Забытый материал" in [t for t, _ in buttons(orphans)]
    assert ADD_NESTED not in [t for t, _ in buttons(orphans)]   # без региона добавлять нечего

    # такой блок можно удалить
    await env.say(ADMIN, callback=find(orphans, "Забытый материал"))
    await env.say(ADMIN, callback=find(last(env, ADMIN), DELETE_BLOCK))
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Да, удалить"))
    with pytest.raises(BlockNotFoundError):
        await env.services.menu.block_detail(orphan)
    assert "Без региона (не видны пользователям)" not in [
        t for t, _ in buttons(await open_region_editor(env))
    ]


@pytest.mark.asyncio
async def test_section_description_is_edited_from_region_picker(env):
    picker = await open_region_editor(env)
    await env.say(ADMIN, callback=find(picker, EDIT_DESC))
    await env.say(ADMIN, "Выберите регион, чтобы узнать о возможностях.")
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Сохранить"))

    assert await section_description(env, 3) == "Выберите регион, чтобы узнать о возможностях."
    assert "Выберите регион, чтобы узнать" in (await open_region_editor(env))["text"]


@pytest.mark.asyncio
async def test_add_region_block_rejects_unknown_region_and_wrong_section(env):
    await env.say(ADMIN, "/admin")
    nonce = env.store.session(ADMIN)["nonce"]

    await env.say(ADMIN, callback=f"a:add_region_block:3:99|{nonce}")
    assert "нельзя добавить" in last(env, ADMIN)["text"]
    await env.say(ADMIN, callback=f"a:add_region_block:1:1|{nonce}")   # обычный раздел
    assert "нельзя добавить" in last(env, ADMIN)["text"]


@pytest.mark.asyncio
async def test_regular_section_editor_is_unchanged(env):
    await open_section_editor(env)           # «О проекте»: сразу список материалов
    labels = [t for t, _ in buttons(last(env, ADMIN))]
    assert "Что здесь можно сделать" in labels and "Выберите регион" not in last(env, ADMIN)["text"]
    assert {EDIT_DESC, ADD_NESTED} <= set(labels)


# --- редактирование и удаление одобренных проектов --------------------------


async def make_project(env, title="Чистая река", approved=True, photos=()):
    pid = await env.services.projects.submit(
        ProjectCreateDTO(
            author_user_id=USER,
            title=title,
            description="Убираем берег реки",
            url="https://example.org/river",
            region_id=1,
            legal_form_id=1,
            activity_kind_id=1,
            stage_id=1,
            photo_tokens=list(photos),
        )
    )
    if approved:
        await env.services.projects.approve(ADMIN, pid)
    return pid


async def open_project_editor(env, title="Чистая река"):
    """Админ: кабинет -> Одобренные проекты -> проект."""
    await env.say(ADMIN, "/admin")
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Одобренные проекты"))
    await env.say(ADMIN, callback=find(last(env, ADMIN), title))
    return last(env, ADMIN)


async def edit_text_field(env, button, value):
    """Нажать кнопку правки поля, ввести значение, подтвердить. Возвращает предпросмотр."""
    await env.say(ADMIN, callback=find(last(env, ADMIN), button))
    await env.say(ADMIN, value)
    return last(env, ADMIN)


@pytest.mark.asyncio
async def test_admin_lists_only_approved_projects_for_editing(env):
    await make_project(env, "Одобренный")
    await make_project(env, "На проверке", approved=False)

    await env.say(ADMIN, "/admin")
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Одобренные проекты"))

    labels = [t for t, _ in buttons(last(env, ADMIN))]
    assert "Одобренный" in labels and "На проверке" not in labels


@pytest.mark.asyncio
async def test_project_editor_shows_card_and_actions(env):
    await make_project(env, photos=["t1", "t2"])

    card = await open_project_editor(env)

    assert "Чистая река" in card["text"] and "Убираем берег реки" in card["text"]
    assert "Забайкальский край" in card["text"] and "https://example.org/river" in card["text"]
    assert card["photos"] == ["t1", "t2"]
    assert {
        "Изменить название", "Изменить описание", "Изменить ссылку", "Убрать ссылку",
        "Заменить фото", "Убрать фото", "Изменить регион", "Изменить форму организации",
        "Изменить направление", "Изменить стадию", "⚠️ Удалить проект ⚠️", "← Назад",
    } <= {t for t, _ in buttons(card)}


@pytest.mark.asyncio
async def test_admin_edits_title_and_description_of_approved_project(env):
    pid = await make_project(env)
    await open_project_editor(env)

    preview = await edit_text_field(env, "Изменить название", "Чистая река Селенга")
    assert "Название:" in preview["text"] and "Чистая река Селенга" in preview["text"]
    assert (await env.services.projects.get(pid)).title == "Чистая река"   # пока не сохранено
    await env.say(ADMIN, callback=find(preview, "Сохранить"))

    saved = last(env, ADMIN)
    assert "Сохранено" in saved["text"] and find(saved, "К проекту")
    await env.say(ADMIN, callback=find(saved, "К проекту"))
    preview = await edit_text_field(env, "Изменить описание", "Новое описание проекта")
    assert "Описание:" in preview["text"]
    await env.say(ADMIN, callback=find(preview, "Сохранить"))

    project = await env.services.projects.get(pid)
    assert (project.title, project.description) == ("Чистая река Селенга", "Новое описание проекта")
    assert project.moderation_status == "approved"           # остался одобренным
    # пользователи видят изменения в списке одобренных проектов
    await env.say(USER, callback="projects:0")
    assert "Чистая река Селенга" in [t for t, _ in buttons(last(env, USER))]
    await env.say(USER, callback=f"project:{pid}")
    assert "Новое описание проекта" in last(env, USER)["text"]


@pytest.mark.asyncio
async def test_project_text_input_is_validated(env):
    pid = await make_project(env)
    await open_project_editor(env)
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Изменить название"))

    await env.say(ADMIN, "x" * 201)

    assert "слишком длинный" in last(env, ADMIN)["text"]
    assert find(last(env, ADMIN), "Отмена") == "cancel"
    assert (await env.services.projects.get(pid)).title == "Чистая река"


@pytest.mark.asyncio
async def test_admin_changes_and_removes_project_link(env):
    pid = await make_project(env)
    await open_project_editor(env)
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Изменить ссылку"))

    for bad in ("http://example.org", "не ссылка", "https://"):
        await env.say(ADMIN, bad)
        assert "https://" in last(env, ADMIN)["text"]
    assert (await env.services.projects.get(pid)).url == "https://example.org/river"

    await env.say(ADMIN, "https://example.org/new")
    preview = last(env, ADMIN)
    assert "Ссылка:" in preview["text"]
    await env.say(ADMIN, callback=find(preview, "Сохранить"))
    assert (await env.services.projects.get(pid)).url == "https://example.org/new"

    await open_project_editor(env)
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Убрать ссылку"))
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Сохранить"))
    assert (await env.services.projects.get(pid)).url is None
    assert "Убрать ссылку" not in [t for t, _ in buttons(await open_project_editor(env))]


@pytest.mark.asyncio
async def test_admin_changes_reference_fields_of_project(env):
    await add_region(env, "Республика Бурятия")
    pid = await make_project(env)
    await open_project_editor(env)

    await env.say(ADMIN, callback=find(last(env, ADMIN), "Изменить регион"))
    picker = last(env, ADMIN)
    assert {"Забайкальский край", "Республика Бурятия"} <= {t for t, _ in buttons(picker)}
    await env.say(ADMIN, callback=find(picker, "Республика Бурятия"))
    preview = last(env, ADMIN)
    assert "Регион: Республика Бурятия" in preview["text"]
    assert (await env.services.projects.get(pid)).region == "Забайкальский край"
    await env.say(ADMIN, callback=find(preview, "Сохранить"))
    assert (await env.services.projects.get(pid)).region == "Республика Бурятия"

    for button, choice, attribute in (
        ("Изменить форму организации", "Инициативная группа", "legal_form"),
        ("Изменить направление", "Образование", "activity_kind"),
        ("Изменить стадию", "Реализуется", "stage"),
    ):
        await open_project_editor(env)
        await env.say(ADMIN, callback=find(last(env, ADMIN), button))
        await env.say(ADMIN, callback=find(last(env, ADMIN), choice))
        await env.say(ADMIN, callback=find(last(env, ADMIN), "Сохранить"))
        assert getattr(await env.services.projects.get(pid), attribute) == choice


@pytest.mark.asyncio
async def test_reference_picker_back_returns_to_project(env):
    await make_project(env)
    await open_project_editor(env)
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Изменить стадию"))
    picker = last(env, ADMIN)

    await env.say(ADMIN, callback=find(picker, "← Назад"), source=picker)

    assert "Чистая река" in last(env, ADMIN)["text"] and "Изменить стадию" in [
        t for t, _ in buttons(last(env, ADMIN))
    ]
    assert env.transport.deleted == env.transport.mids_of(picker)


@pytest.mark.asyncio
async def test_admin_replaces_and_removes_project_photos(env):
    pid = await make_project(env, photos=["old"])
    await open_project_editor(env)
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Заменить фото"))

    await env.say(ADMIN, "просто текст")
    assert "фотографий" in last(env, ADMIN)["text"]

    await env.say(ADMIN, photos=["n1", "n2", "n1"])
    preview = last(env, ADMIN)
    assert preview["photos"] == ["n1", "n2"]                       # дубликаты убраны
    await env.say(ADMIN, callback=find(preview, "Сохранить"))
    assert (await env.services.projects.get(pid)).photo_tokens == ["n1", "n2"]

    await open_project_editor(env)
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Убрать фото"))
    await env.say(ADMIN, callback=find(last(env, ADMIN), "Сохранить"))
    assert (await env.services.projects.get(pid)).photo_tokens == []


@pytest.mark.asyncio
async def test_admin_deletes_approved_project(env):
    pid = await make_project(env, photos=["t1"])
    other = await make_project(env, "Другой проект")
    await open_project_editor(env)
    await env.say(ADMIN, callback=find(last(env, ADMIN), "⚠️ Удалить проект ⚠️"))

    confirm = last(env, ADMIN)
    assert "Чистая река" in confirm["text"] and "нельзя отменить" in confirm["text"]
    assert (await env.services.projects.get(pid)).title == "Чистая река"   # до подтверждения цел

    await env.say(ADMIN, callback=find(confirm, "Да, удалить"))

    assert "удалён" in last(env, ADMIN)["text"]
    with pytest.raises(ProjectNotFoundError):
        await env.services.projects.get(pid)
    assert (await env.services.projects.get(other)).title == "Другой проект"
    async with env.db.session_factory() as session:
        from sqlalchemy import func, select

        from db.models import ProjectPhoto

        assert await session.scalar(select(func.count(ProjectPhoto.photo_id))) == 0

    # пользователи больше не видят проект
    await env.say(USER, callback="projects:0")
    assert [t for t, _ in buttons(last(env, USER)) if t != "В меню"] == ["Другой проект"]
    await env.say(USER, callback=f"project:{pid}")
    assert "Не удалось найти" in last(env, USER)["text"]

    # «К списку» ведёт в список оставшихся одобренных проектов
    await env.say(ADMIN, callback=find(last(env, ADMIN), "К списку"))
    assert "Другой проект" in [t for t, _ in buttons(last(env, ADMIN))]


@pytest.mark.asyncio
async def test_admin_can_cancel_project_deletion(env):
    pid = await make_project(env)
    await open_project_editor(env)
    await env.say(ADMIN, callback=find(last(env, ADMIN), "⚠️ Удалить проект ⚠️"))

    await env.say(ADMIN, callback=find(last(env, ADMIN), "Отменить"))

    assert (await env.services.projects.get(pid)).title == "Чистая река"
    assert "Изменить название" in [t for t, _ in buttons(last(env, ADMIN))]   # вернулись в редактор


@pytest.mark.asyncio
async def test_project_deletion_is_protected_from_double_confirmation(env):
    pid = await make_project(env)
    await open_project_editor(env)
    await env.say(ADMIN, callback=find(last(env, ADMIN), "⚠️ Удалить проект ⚠️"))
    confirm = last(env, ADMIN)
    assert env.store.claim(f"delproject:{pid}", ADMIN)   # параллельное нажатие уже взяло блокировку

    await env.say(ADMIN, callback=find(confirm, "Да, удалить"))

    assert "уже удаляется или удалён" in last(env, ADMIN)["text"]
    assert (await env.services.projects.get(pid)).title == "Чистая река"


@pytest.mark.asyncio
async def test_pending_project_cannot_be_opened_in_editor(env):
    pid = await make_project(env, "На проверке", approved=False)
    await env.say(ADMIN, "/admin")
    nonce = env.store.session(ADMIN)["nonce"]

    await env.say(ADMIN, callback=f"a:editproject:{pid}|{nonce}")

    assert "только одобренные" in last(env, ADMIN)["text"]
    assert "Изменить название" not in [t for t, _ in buttons(last(env, ADMIN))]


@pytest.mark.asyncio
async def test_non_admin_cannot_edit_or_delete_projects(env):
    pid = await make_project(env)
    for callback in (
        "a:approved:0|x", f"a:editproject:{pid}|x", f"a:delete_project:{pid}|x",
        "a:delete_project_do|x", "a:save|x",
    ):
        await env.say(USER, callback=callback)
        assert "только для администраторов" in last(env, USER)["text"]
    assert (await env.services.projects.get(pid)).title == "Чистая река"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "button", ["Изменить название", "Изменить описание", "Изменить ссылку", "Заменить фото"]
)
async def test_project_edit_prompts_have_cancel_to_admin_menu(env, button):
    await make_project(env)
    await open_project_editor(env)
    await env.say(ADMIN, callback=find(last(env, ADMIN), button))
    prompt = last(env, ADMIN)

    assert find(prompt, "Отмена") == "cancel" and "/cancel" not in prompt["text"]
    await env.say(ADMIN, callback=find(prompt, "Отмена"))

    assert last(env, ADMIN)["text"].startswith(ADMIN_MENU)


@pytest.mark.asyncio
async def test_project_service_rules(env):
    projects = env.services.projects
    pid = await make_project(env)

    with pytest.raises(AdminAuthorizationFailedError):
        await projects.update_project(USER, ProjectUpdateDTO(id=pid, title="Чужой"))
    with pytest.raises(AdminAuthorizationFailedError):
        await projects.delete(USER, pid)
    with pytest.raises(ProjectNotFoundError):
        await projects.update_project(ADMIN, ProjectUpdateDTO(id=999, title="Нет"))
    for field in ("region_id", "legal_form_id", "activity_kind_id", "stage_id"):
        with pytest.raises(InvalidArgumentError):
            broken = ProjectUpdateDTO(id=pid, title="Не должно сохраниться", **{field: 999})
            await projects.update_project(ADMIN, broken)
    assert (await projects.get(pid)).title == "Чистая река"        # ничего не изменилось

    await projects.update_project(ADMIN, ProjectUpdateDTO(id=pid, title="Новое", stage_id=2))
    changed = await projects.get(pid)
    assert (changed.title, changed.stage) == ("Новое", "Реализуется")
    assert changed.moderation_status == "approved"


@pytest.mark.asyncio
async def test_two_databases_are_separate(env):
    await env.say(USER, "/start")
    state_tables = {r[0] for r in env.store.db.execute("SELECT name FROM sqlite_master")}
    assert {"sessions", "deliveries"} <= state_tables
    assert (
        not {"projects", "menu_sections", "user_questions", "admin_info", "block_photo"}
        & state_tables
    )


@pytest.mark.asyncio
async def test_build_services_requires_admin():
    database = Database(":memory:", schema_path="schema.sql")
    await database.init_schema()
    try:
        with pytest.raises(ConfigError, match="ADMIN_IDS"):
            await build_services(database)
    finally:
        await database.close()


# --- режимы запуска -------------------------------------------------------


class FakeBot:
    def __init__(self, subscriptions=()):
        self._subs = [SimpleNamespace(url=u) for u in subscriptions]
        self.calls = []

    async def get_subscriptions(self):
        return SimpleNamespace(subscriptions=self._subs)

    async def delete_webhook(self):
        self.calls.append("delete_webhook")
        self._subs = []

    async def subscribe_webhook(self, **kwargs):
        self.calls.append(("subscribe_webhook", kwargs))


class FakeDispatcher:
    def __init__(self):
        self.calls = []

    async def start_polling(self, bot):
        self.calls.append("start_polling")

    async def handle_webhook(self, bot, **kwargs):
        self.calls.append(("handle_webhook", kwargs))


SECRET = "s" * 24


@pytest.mark.asyncio
async def test_polling_starts_when_no_webhook_subscription():
    bot, dp = FakeBot(), FakeDispatcher()
    await run_polling(bot, dp, Settings(token="t"))
    assert dp.calls == ["start_polling"]


@pytest.mark.asyncio
async def test_polling_refuses_when_webhook_exists_unless_dropped():
    bot, dp = FakeBot(["https://x/max/webhook"]), FakeDispatcher()
    with pytest.raises(SystemExit):
        await run_polling(bot, dp, Settings(token="t"))
    assert dp.calls == [] and bot.calls == []

    await run_polling(bot, dp, Settings(token="t", drop_webhook=True))
    assert bot.calls == ["delete_webhook"] and dp.calls == ["start_polling"]


@pytest.mark.asyncio
async def test_webhook_subscribes_and_serves():
    bot, dp = FakeBot(), FakeDispatcher()
    settings = Settings.from_env(
        {
            "MAX_BOT_TOKEN": "t",
            "BOT_MODE": "webhook",
            "MAX_WEBHOOK_SECRET": SECRET,
            "WEBHOOK_URL": "https://bot.example.org/hook",
            "PORT": "9000",
        }
    )
    settings.validate()
    await run_webhook(bot, dp, settings)

    ((name, kwargs),) = bot.calls
    assert name == "subscribe_webhook"
    assert kwargs["url"] == "https://bot.example.org/hook"
    assert kwargs["secret"] == SECRET
    assert kwargs["update_types"] == UPDATE_TYPES
    ((name, kwargs),) = dp.calls
    assert (name, kwargs["path"], kwargs["port"], kwargs["secret"]) == (
        "handle_webhook",
        "/hook",
        9000,
        SECRET,
    )


def test_settings_validation():
    with pytest.raises(ConfigError, match="MAX_BOT_TOKEN"):
        Settings(token="").validate()
    with pytest.raises(ConfigError, match="Неизвестный режим"):
        Settings(token="t", mode="magic").validate()
    with pytest.raises(ConfigError, match="MAX_WEBHOOK_SECRET"):
        Settings(token="t", mode="webhook", webhook_secret="short").validate()
    with pytest.raises(ConfigError, match="https"):
        Settings(
            token="t", mode="webhook", webhook_secret=SECRET, webhook_url="http://x/y"
        ).validate()
    Settings(token="t", mode="polling").validate()  # секрет для polling не нужен


def test_settings_from_env_defaults():
    s = Settings.from_env({"MAX_BOT_TOKEN": "t", "ADMIN_IDS": "1, 2"})
    assert (s.mode, s.admin_ids, s.webhook_path) == ("polling", frozenset({1, 2}), "/max/webhook")
    assert json.dumps(str(s.schema_path)).endswith('schema.sql"')