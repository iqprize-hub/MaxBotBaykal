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
from dto import BlockCreateDTO, BlockUpdateDTO, QuestionCreateDTO

ADMIN, USER = 1, 2


class FakeTransport:
    def __init__(self):
        self.sent = []

    async def send(self, target, body):
        self.sent.append((target, body))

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
    counter = iter(range(10_000))

    async def say(uid, text="", callback="", photos=()):
        event = Incoming(
            uid, f"e{next(counter)}", text=text, callback=callback, photos=list(photos)
        )
        await app.handle(event)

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
async def test_menu_comes_from_business_db(env):
    await env.say(USER, "/start")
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
    assert all(cb in {"home", "section:1"} or cb.startswith("section") for _, cb in buttons(view))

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
        BlockCreateDTO(menu_section_id=1, title="Т", body="Б", photo_tokens=["x", "y", "z"]),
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

    monkeypatch.setattr(env.services.questions, "answer", boom)
    await env.say(ADMIN, "Ответ")
    assert "Не удалось завершить действие" in env.transport.to(ADMIN)[-1]["text"]

    monkeypatch.setattr(env.services.questions, "answer", real)
    await env.say(ADMIN, "Ответ")
    assert (await env.services.questions.get_question(qid)).answered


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
