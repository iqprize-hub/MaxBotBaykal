import asyncio
import contextvars
import json
import logging
import re

from dto import (
    BlockCreateDTO,
    BlockUpdateDTO,
    MenuKind,
    ProjectCreateDTO,
    ProjectUpdateDTO,
    QuestionCreateDTO,
    SectionCreateDTO,
    SectionUpdateDTO,
)
from dto.menu import PHOTOS_MAX
from exceptions import (
    ArgumentError,
    ForbiddenError,
    NotFoundError,
    OperationError,
    ServiceError,
)

from .domain import (
    BACK_PREFIX,
    CANCEL_CALLBACK,
    PAGE_SIZE,
    Services,
    back_button,
    keyboard,
    message,
    valid_url,
    with_cancel,
)

log = logging.getLogger(__name__)

# Правка одобренного проекта: какие поля можно менять в экране «a:edit» (по виду объекта).
EDITABLE_FIELDS = {
    "block": ("title", "body", "photos"),
    "project": ("title", "description", "url", "photos"),
}
# Справочные поля проекта: ключ в callback -> (поле DTO, метод ReferenceService, подпись).
PROJECT_REFS = {
    "region": ("region_id", "regions", "Регион"),
    "legal_form": ("legal_form_id", "legal_forms", "Форма организации"),
    "activity_kind": ("activity_kind_id", "activity_kinds", "Направление"),
    "stage": ("stage_id", "stages", "Стадия"),
}
PROJECT_FIELD_PROMPTS = {
    "title": "Пришлите новое название проекта. До 200 символов.",
    "description": "Пришлите новое описание проекта. До 3500 символов.",
    "url": "Пришлите новую ссылку на проект, она должна начинаться с https://. До 500 символов.",
    "photos": "Пришлите от 1 до 10 фото проекта (как изображения, не файлом). "
    "Они заменят текущие.",
}
PROJECT_FIELD_LABELS = {"title": "Название", "description": "Описание", "url": "Ссылка"}

# id обрабатываемого события: все сообщения, отправленные в ответ на него, образуют «экран».
_current_event = contextvars.ContextVar("current_event", default="")


def user_error_text(exc: Exception) -> str:
    """Понятный пользователю текст для ошибки сервисного слоя."""
    if isinstance(exc, ForbiddenError):
        return "🔒 Доступ только для администраторов."
    if isinstance(exc, NotFoundError):
        return (
            "Не удалось найти запрошенные данные. Возможно, их уже удалили. Откройте меню заново."
        )
    if isinstance(exc, (ArgumentError, OperationError)):
        # Сообщения этих исключений написаны в сервисах для людей.
        return f"{exc}. Данные не сброшены."
    return "Не удалось завершить действие. Данные не сброшены. \
Попробуйте /start или обратитесь к администратору."


class Application:
    # Пауза между удалениями: MAX разрешает не более 2 удалений в секунду в одном диалоге.
    DELETE_INTERVAL = 0.6

    def __init__(self, services: Services, store, transport):
        self.services, self.store, self.transport = services, store, transport
        self.locks = {}
        self.delivery_lock = asyncio.Lock()
        self.delete_locks = {}
        self.delete_tasks = set()

    async def admin_ids(self):
        await self.services.admin.reload()
        return self.services.admin.ids()

    def send(self, uid, text, buttons=None, photos=None, admin_only=False):
        body = message(text, buttons, photos)
        body["admin_only"] = admin_only
        body["screen"] = _current_event.get()
        self.store.enqueue(self.store.next_id(), uid, body)

    async def flush(self):
        async with self.delivery_lock:
            for row in self.store.pending():
                body = json.loads(row["body"])
                if body.get("admin_only") and row["target"] not in await self.admin_ids():
                    self.store.delivery_status(row["id"], "cancelled")
                    continue
                if not self.store.take_delivery(row["id"]):
                    continue
                try:
                    mids = await self.transport.send(row["target"], body)
                except Exception as exc:
                    # Never repeat an ambiguous send: the server may have accepted it.
                    status = "failed" if getattr(exc, "definite", False) else "uncertain"
                    self.store.delivery_status(row["id"], status)
                    log.warning("Delivery %s: %s (%s)", row["id"], status, type(exc).__name__)
                else:
                    self.store.delivery_status(row["id"], "sent")
                    if mids:
                        screen = body.get("screen") or row["id"]
                        self.store.add_screen_messages(row["target"], screen, mids)

    async def handle(self, event):
        async with self.locks.setdefault(event.user_id, asyncio.Lock()):
            if not event.private or not self.store.begin_event(event.event_id):
                return
            leaving = ""
            if event.callback.startswith(BACK_PREFIX):
                event.callback = event.callback[len(BACK_PREFIX):]
                leaving = event.source_mid
            token = _current_event.set(event.event_id)
            failed = False
            try:
                try:
                    await self.route(event)
                except Exception as exc:
                    failed = True
                    if isinstance(exc, ServiceError):
                        log.warning("Event failed: %s: %s", type(exc).__name__, exc)
                    else:
                        log.exception("Event failed")
                    self.send(event.user_id, user_error_text(exc), self.back())
                await self.flush()
            finally:
                _current_event.reset(token)
            # Экран, с которого ушли, удаляем только после того, как новый уже отправлен.
            if leaving and not failed:
                self.delete_screen(event.user_id, leaving)

    def delete_screen(self, uid, mid):
        """Удаляет в фоне все сообщения экрана, к которому относится mid."""
        mids = self.store.screen_messages(uid, mid) or [mid]
        task = asyncio.create_task(self._delete_messages(uid, mids))
        self.delete_tasks.add(task)
        task.add_done_callback(self.delete_tasks.discard)

    async def _delete_messages(self, uid, mids):
        delete = getattr(self.transport, "delete", None)
        if delete is None:
            return
        async with self.delete_locks.setdefault(uid, asyncio.Lock()):
            for mid in mids:
                try:
                    await delete(mid)
                except Exception as exc:
                    # Сообщение уже удалено пользователем или слишком старое — не критично.
                    log.warning("Не удалось удалить сообщение %s: %s", mid, type(exc).__name__)
                self.store.forget_messages([mid])
                await asyncio.sleep(self.DELETE_INTERVAL)

    async def drain(self, timeout=10):
        """Дожидается фоновых удалений (при остановке бота и в тестах)."""
        if self.delete_tasks:
            await asyncio.wait(set(self.delete_tasks), timeout=timeout)

    def buttons(self, uid, *items):
        nonce = self.store.session(uid)["nonce"]
        return keyboard(*[(label, f"{action}|{nonce}") for label, action in items])

    def back(self):
        return keyboard(("В меню", "home"))

    async def home(self, uid):
        self.store.set_session(uid)
        sections = await self.services.menu.main_menu()
        self.send(
            uid,
            "Выбери раздел, по которому у тебя есть вопрос. Мы обязательно дадим на него ответ",  # noqa: E501
            keyboard(*[(s.title, f"section:{s.id}") for s in sections]),
        )

    async def cancel(self, uid, s):
        """Отмена текущего ввода: админ возвращается в меню админа, остальные — в меню."""
        in_admin_flow = s["phase"].startswith("a:") or s["phase"] == "admin"
        if in_admin_flow and uid in await self.admin_ids():
            await self.admin(uid)
        else:
            await self.home(uid)

    async def admin(self, uid):
        self.store.set_session(uid, "admin")
        self.send(
            uid,
            "🛠 Кабинет администратора\nВыберите, с чем поработаем.",
            self.buttons(
                uid,
                ("Проекты на проверке", "a:pending:0"),
                ("Одобренные проекты", "a:approved:0"),
                ("Вопросы без ответа", "a:questions:0"),
                ("Редактировать информацию", "a:edit_menu"),
                ("В меню", "home"),
            ),
        )

    async def route(self, e):
        uid, raw = e.user_id, e.callback
        s = self.store.session(uid)
        admin_action = (
            raw.startswith(("a:", "inbox:")) or s["phase"].startswith("a:") or e.text == "/admin"
        )
        if admin_action:
            await self.services.admin.reload()
        if admin_action and not self.services.admin.is_admin(uid):
            self.store.set_session(uid)
            self.send(uid, "🔒 Доступ только для администраторов.", self.back())
            return
        if e.text == "/start":
            self.send(
                uid,
                "Привет! Я чат-бот программы"
                "Ай! Байкальская деревня! "
                "Я здесь, чтобы помочь разобраться "
                "в действующих программах "
                "развития, поддержки сельских "
                "инициатив и проектов Байкальского "
                "региона, а также ответить на "
                "всевозможные твои вопросы!",
            self.back()
            )
            return
        if e.text == "/cancel" or raw == CANCEL_CALLBACK:
            await self.cancel(uid, s)
            return
        if e.text == "/menu" or raw == "home":
            await self.home(uid)
            return
        if e.text == "/admin":
            await self.admin(uid)
            return
        if e.text == "/help":
            self.send(
                uid,
                "Выбирайте раздел кнопками, а кнопка «Отмена» прерывает заполнение. /menu открывает меню. Фото отправляйте именно как фото, а не как файл.",  # noqa: E501
                self.back(),
            )
            return
        if raw:
            if raw == "inbox:admin":
                await self.admin(uid)
                return
            if raw.startswith("inbox:a:"):
                parts = raw.split(":")[2:]
                if len(parts) == 2 and parts[0] in ["answer", "project"] and parts[1].isdigit():
                    await self.admin_action(uid, parts, s)
                return
            action, _, nonce = raw.partition("|")
            # Недоступная для публичного просмотра навигация доступна только для чтения. \
                # Все изменения привязываются к пользовательской сессии.
            if "|" in raw and nonce != s["nonce"]:
                self.send(
                    uid, "Эта кнопка уже устарела. Откройте нужный раздел заново.", self.back()
                )
                return
            if action.startswith(("a:", "f:")) and not nonce:
                self.send(uid, "Кнопка недействительна.", self.back())
                return
            await self.callback(uid, action, s)
        elif s["phase"]:
            await self.input(uid, e, s)
        else:
            await self.home(uid)

    async def callback(self, uid, action, s):
        parts = action.split(":")
        if action == "home":
            await self.home(uid)
        elif parts[0] == "section":
            section = next(
                (x for x in await self.services.menu.main_menu() if x.id == int(parts[1])), None
            )
            if not section:
                return
            if section.kind == MenuKind.BEST_PRACTICES:
                self.store.set_session(uid)
                self.send(
                    uid,
                    "🌱 Лучшие практики\nПосмотрите одобренные проекты или предложите свой.",
                    keyboard(
                        ("Посмотреть проекты", "projects:0"),
                        ("Предложить проект", "newproject"),
                        ("В меню", "home"),
                    ),
                )
            elif section.kind == MenuKind.ASK_QUESTION:
                self.store.set_session(uid, "q:title", {})
                self.send(
                    uid,
                    "💬 На какую тему ваш вопрос? Напишите короткий заголовок.",
                    with_cancel(),
                )
            elif section.kind == MenuKind.MY_REGION:
                await self.region_menu(uid, 0)
            else:
                await self.blocks(uid, section.id, 0)
        elif parts[0] in ["blocks", "region"]:
            await self.blocks(uid, int(parts[1]), int(parts[2]), parts[0] == "region")
        elif parts[0] == "regions":
            await self.region_menu(uid, int(parts[1]))
        elif parts[0] == "block":
            await self.block(uid, int(parts[1]))
        elif parts[0] == "subblocks":
            await self.sub_blocks(uid, int(parts[1]), int(parts[2]))
        elif action == "newproject":
            self.store.set_session(uid, "p:title", {"photo_tokens": []})
            self.send(uid, "🌱 Как называется ваш проект?\nДо 200 символов.", with_cancel())
        elif parts[0] == "projects":
            await self.projects(uid, int(parts[1]))
        elif parts[0] == "project":
            await self.project(uid, int(parts[1]))
        elif parts[0] == "f":
            await self.form_action(uid, parts[1:], s)
        elif parts[0] == "a":
            await self.admin_action(uid, parts[1:], s)
        else:
            self.send(uid, "Кнопка недействительна. Откройте меню.", self.back())

    async def region_menu(self, uid, page):
        refs = await self.services.references.regions()
        buttons = self.reference_buttons(refs, page, "region", "regions")
        sections = await self.services.menu.main_menu()
        section = next((x for x in sections if x.kind == MenuKind.MY_REGION), None)
        text = section.description if section and section.description else "📍 Выберите регион"
        self.send(uid, text, keyboard(*buttons, ("В меню", "home")))

    @staticmethod
    def reference_buttons(items, page, prefix, page_prefix):
        if page < 0 or (page and page * PAGE_SIZE >= len(items)):
            raise ValueError("Invalid page")
        suffix = ":0" if prefix == "region" else ""
        buttons = [
            (r.name, f"{prefix}:{r.id}{suffix}")
            for r in items[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
        ]
        if page:
            buttons.append(back_button(f"{page_prefix}:{page - 1}"))
        if (page + 1) * PAGE_SIZE < len(items):
            buttons.append(("Дальше →", f"{page_prefix}:{page + 1}"))
        return buttons

    async def reference_page(self, uid, phase, page=0):
        title, method = {
            "p:region_id": ("Выберите регион", "regions"),
            "p:legal_form_id": ("Выберите форму организации", "legal_forms"),
            "p:activity_kind_id": ("Выберите направление", "activity_kinds"),
            "p:stage_id": ("На какой стадии проект?", "stages"),
        }[phase]
        items = await getattr(self.services.references, method)()
        self.send(
            uid,
            title,
            with_cancel(
                self.buttons(uid, *self.reference_buttons(items, page, "f:ref", "f:refpage"))
            ),
        )

    async def blocks(self, uid, sid, page, region=False, edit=False):
        data = await (
            self.services.menu.region_blocks(sid, page)
            if region
            else self.services.menu.section_blocks(sid, page)
        )
        prefix = "a:editblock" if edit else "block"
        buttons = [(b.title, f"{prefix}:{b.id}") for b in data.items]
        base = f"region:{sid}" if region else f"blocks:{sid}"
        if page:
            buttons.append(back_button(f"{base}:{page - 1}"))
        if (page + 1) * data.page_size < data.total:
            buttons.append(("Дальше →", f"{base}:{page + 1}"))
        if edit:
            if page:
                buttons.append(("Предыдущие материалы", f"a:editsection:{sid}:{page - 1}"))
            if (page + 1) * data.page_size < data.total:
                buttons.append(("Следующие материалы", f"a:editsection:{sid}:{page + 1}"))
            buttons = [
                (label, action)
                for label, action in buttons
                if not action.startswith(("blocks:", "region:"))
            ]
            sections = await self.services.menu.main_menu()
            section = next((x for x in sections if x.id == sid), None)
            # Переименовывать можно только обычные разделы: системные защищены MenuService.
            if section and section.kind == MenuKind.CONTENT:
                buttons.append(("📝 Изменить описание 📝", f"a:edit_section_description:{sid}"))
                if section.description:
                    buttons.append(("🗑 Убрать описание 🗑", f"a:clear_section_description:{sid}"))
                buttons.append(("✏️ Редактировать название раздела ✏️", f"a:edit_section_title:{sid}"))
                buttons.append(('➕ Добавить вложенный раздел ➕', f"a:add_nested_section:{sid}"))
                buttons.append(("⚠️ Удалить блок меню ⚠️", f"a:delete_section:{sid}"))
            self.store.set_session(uid, "a:editlist")
            text = "✏️ Выберите материал для редактирования"
            if section and section.description:
                text += f"\n\n📝 Описание раздела:\n{section.description}"
            self.send(uid, text, self.buttons(uid, *buttons, ("К разделам", "a:edit_menu")))
        else:
            # Описание раздела заменяет стандартную подпись над списком материалов.
            description = None
            if not region:
                sections = await self.services.menu.main_menu()
                description = next((x.description for x in sections if x.id == sid), None)
            if description:
                text = description if data.items else f"{description}\n\nМатериалов пока нет."
            else:
                text = "📚 Выберите материал" if data.items else "Материалов пока нет."
            self.send(uid, text, keyboard(*buttons, ("В меню", "home")))

    async def edit_regions(self, uid, sid, page=0):
        """Редактирование «Возможностей в моём регионе»: сначала выбираем регион."""
        sections = await self.services.menu.main_menu()
        section = next((x for x in sections if x.id == sid), None)
        if section is None or section.kind != MenuKind.MY_REGION:
            self.send(uid, "Раздел не найден.", self.buttons(uid, ("К разделам", "a:edit_menu")))
            return
        regions = await self.services.references.regions()
        if page < 0 or page * PAGE_SIZE >= max(len(regions), 1):
            page = 0
        buttons = [
            (r.name, f"a:editregion:{sid}:{r.id}:0")
            for r in regions[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
        ]
        if page:
            buttons.append(("← Предыдущие", f"a:editregions:{sid}:{page - 1}"))
        if (page + 1) * PAGE_SIZE < len(regions):
            buttons.append(("Следующие →", f"a:editregions:{sid}:{page + 1}"))
        # Блоки без региона пользователям не видны, но администратор должен уметь их удалить.
        if (await self.services.menu.region_blocks(None, 0, sid)).total:
            buttons.append(("Без региона (не видны пользователям)", f"a:editregion:{sid}:0:0"))
        # Описание относится ко всему разделу, а не к конкретному региону.
        buttons.append(("📝 Изменить описание 📝", f"a:edit_section_description:{sid}"))
        if section.description:
            buttons.append(("🗑 Убрать описание 🗑", f"a:clear_section_description:{sid}"))
        text = "📍 Выберите регион, в котором нужно изменить информацию."
        if section.description:
            text += f"\n\n📝 Описание раздела:\n{section.description}"
        self.store.set_session(uid, "a:editlist")
        self.send(uid, text, self.buttons(uid, *buttons, ("К разделам", "a:edit_menu")))

    async def edit_region_blocks(self, uid, sid, rid, page=0):
        """Материалы выбранного региона (rid=0 — материалы без региона)."""
        regions = await self.services.references.regions()
        region = next((r for r in regions if r.id == rid), None)
        if rid and region is None:
            self.send(
                uid, "Регион не найден.", self.buttons(uid, back_button(f"a:editsection:{sid}:0"))
            )
            return
        data = await self.services.menu.region_blocks(rid or None, page, sid)
        base = f"a:editregion:{sid}:{rid}"
        buttons = [(b.title, f"a:editblock:{b.id}") for b in data.items]
        if page:
            buttons.append(("Предыдущие материалы", f"{base}:{page - 1}"))
        if (page + 1) * data.page_size < data.total:
            buttons.append(("Следующие материалы", f"{base}:{page + 1}"))
        if rid:
            buttons.append(("➕ Добавить вложенный раздел ➕", f"a:add_region_block:{sid}:{rid}"))
        buttons.append(back_button(f"a:editsection:{sid}:0"))
        name = region.name if region else "Без региона"
        text = f"📍 {name}\n" + (
            "Выберите материал для редактирования."
            if data.items
            else "Материалов пока нет."
        )
        self.store.set_session(uid, "a:editlist")
        self.send(uid, text, self.buttons(uid, *buttons))

    async def block(self, uid, bid):
        item = await self.services.menu.block_detail(bid)
        children = await self.services.menu.child_blocks(bid, 0)
        # Сначала вложенные блоки, затем источник и навигация.
        buttons = self.child_buttons(children, bid)
        if item.source_url and valid_url(item.source_url):
            buttons.append([{"text": "Открыть источник", "url": item.source_url}])
        buttons.extend(await self.block_back(item))
        self.send(uid, f"{item.title}\n\n{item.body}", buttons, item.photo_tokens)

    async def sub_blocks(self, uid, bid, page):
        """Следующие страницы вложенных блоков (первая страница показана вместе с текстом)."""
        item = await self.services.menu.block_detail(bid)
        children = await self.services.menu.child_blocks(bid, page)
        buttons = self.child_buttons(children, bid)
        buttons.extend(self.back())
        self.send(uid, f"📚 {item.title}\nВыберите материал", buttons)

    @staticmethod
    def child_buttons(data, bid):
        """Кнопки вложенных блоков с пагинацией (строки клавиатуры)."""
        buttons = [(b.title, f"block:{b.id}") for b in data.items]
        if data.page:
            # С первой подстраницы возвращаемся к самому блоку, с остальных — на предыдущую.
            back = f"block:{bid}" if data.page == 1 else f"subblocks:{bid}:{data.page - 1}"
            buttons.append(back_button(back))
        if (data.page + 1) * data.page_size < data.total:
            buttons.append(("Дальше →", f"subblocks:{bid}:{data.page + 1}"))
        return keyboard(*buttons)

    async def block_back(self, item):
        """Навигация из блока: «Назад» к родителю (или к разделу) и «В меню»."""
        if item.parent_block_id is not None:
            target = f"block:{item.parent_block_id}"
        else:
            sections = await self.services.menu.main_menu()
            kind = next((x.kind for x in sections if x.id == item.section_id), None)
            if kind == MenuKind.MY_REGION and item.region_id is not None:
                target = f"region:{item.region_id}:0"
            else:
                target = f"section:{item.section_id}"
        return keyboard(back_button(target), ("В меню", "home"))

    async def projects(self, uid, page, pending=False):
        data = await (
            self.services.projects.pending_projects(uid, page)
            if pending
            else self.services.projects.approved_projects(page)
        )
        prefix = "a:project" if pending else "project"
        buttons = [(x.title, f"{prefix}:{x.id}") for x in data.items]
        base = "a:pending" if pending else "projects"
        if page:
            buttons.append(back_button(f"{base}:{page - 1}"))
        if (page + 1) * data.page_size < data.total:
            buttons.append(("Дальше →", f"{base}:{page + 1}"))
        if pending:
            self.store.set_session(uid, "a:list")
            self.send(
                uid,
                "📋 Проекты на проверке" if data.items else "✅ Новых проектов нет.",
                self.buttons(uid, *buttons, ("В кабинет", "a:home")),
            )
        else:
            self.send(
                uid,
                "🌱 Одобренные проекты" if data.items else "Одобренных проектов пока нет.",
                keyboard(*buttons, ("В меню", "home")),
            )

    async def approved_admin(self, uid, page):
        """Админ: список одобренных проектов, из которого проект открывается на редактирование."""
        data = await self.services.projects.approved_projects(page)
        buttons = [(x.title, f"a:editproject:{x.id}") for x in data.items]
        if page:
            buttons.append(back_button(f"a:approved:{page - 1}"))
        if (page + 1) * data.page_size < data.total:
            buttons.append(("Дальше →", f"a:approved:{page + 1}"))
        self.store.set_session(uid, "a:list")
        self.send(
            uid,
            "✅ Одобренные проекты. Выберите проект для редактирования."
            if data.items
            else "Одобренных проектов пока нет.",
            self.buttons(uid, *buttons, ("В кабинет", "a:home")),
        )

    async def edit_project(self, uid, pid):
        """Карточка одобренного проекта с кнопками правки и удаления."""
        p = await self.services.projects.get(pid)
        if p.moderation_status != "approved":
            self.send(
                uid,
                "Редактировать можно только одобренные проекты.",
                self.buttons(uid, ("К списку", "a:approved:0")),
            )
            return
        self.store.set_session(uid, "a:edit", {"kind": "project", "id": pid, "changes": {}})
        text = (
            f"✏️ {p.title}\n{p.region} · {p.legal_form} · {p.activity_kind} · {p.stage}\n"
            f"Ссылка: {p.url or 'не указана'}\nФото: {len(p.photo_tokens)}\n\n{p.description}"
        )
        buttons = [
            ("Изменить название", "a:field:title"),
            ("Изменить описание", "a:field:description"),
            ("Изменить ссылку", "a:field:url"),
        ]
        if p.url:
            buttons.append(("Убрать ссылку", "a:clear_project_url"))
        buttons.append(("Заменить фото", "a:field:photos"))
        if p.photo_tokens:
            buttons.append(("Убрать фото", "a:clear_photo"))
        buttons += [
            ("Изменить регион", "a:pickref:region:0"),
            ("Изменить форму организации", "a:pickref:legal_form:0"),
            ("Изменить направление", "a:pickref:activity_kind:0"),
            ("Изменить стадию", "a:pickref:stage:0"),
            ("⚠️ Удалить проект ⚠️", f"a:delete_project:{pid}"),
            back_button("a:approved:0"),
            ("В кабинет", "a:home"),
        ]
        self.send(uid, text, self.buttons(uid, *buttons), p.photo_tokens)

    async def project(self, uid, pid, pending=False):
        p = await self.services.projects.get(pid)
        if not pending and p.moderation_status != "approved":
            self.send(uid, "Проект пока недоступен.", self.back())
            return
        body = f"{p.title}\n{p.region} · {p.legal_form} · {p.activity_kind} · {p.stage}\n\n{p.description}"  # noqa: E501
        if pending:
            self.store.set_session(uid, "a:project", {"id": pid})
            buttons = self.buttons(
                uid,
                ("Одобрить", f"a:approve:{pid}"),
                ("Отклонить", f"a:reject:{pid}"),
                ("К списку", "a:pending:0"),
            )
        else:
            buttons = self.back()
        if p.url and valid_url(p.url):
            buttons.insert(0, [{"text": "Сайт проекта", "url": p.url}])
        self.send(uid, body, buttons, p.photo_tokens)

    async def advance(self, uid, phase, data):
        self.store.set_session(uid, phase, data)
        prompts = {
            "p:description": "Расскажите, что делает проект. До 3500 символов.",
            "p:url": "Пришлите https-ссылку на проект или пропустите.",
            "q:text": "Напишите сам вопрос. До 3500 символов.",
            "q:phone": "Можно оставить телефон для связи. Это необязательно.",
            "q:email": "Можно оставить email. Это необязательно.",
        }
        refs = {
            "p:region_id": ("Выберите регион", "regions"),
            "p:legal_form_id": ("Выберите форму организации", "legal_forms"),
            "p:activity_kind_id": ("Выберите направление", "activity_kinds"),
            "p:stage_id": ("На какой стадии проект?", "stages"),
        }
        if phase in refs:
            await self.reference_page(uid, phase)
        elif phase == "p:photos":
            self.send(
                uid,
                f"📷 Пришлите до 10 фото. Уже добавлено: {len(data['photo_tokens'])}.\nМожно продолжить без фото.",  # noqa: E501
                with_cancel(self.buttons(uid, ("Готово", "f:photos"))),
            )
        elif phase.endswith("review"):
            if phase == "p:review":
                body = f"Проверьте проект перед отправкой 👇\n\n{data['title']}\n{data['description']}\n{data.get('url') or ''}\nФото: {len(data['photo_tokens'])}"  # noqa: E501
                label, action = "Отправить проект", "f:submitproject"
            else:
                body = f"Проверьте вопрос 👇\n\n{data['title']}\n{data['text']}\nТелефон: {data.get('phone') or 'не указан'}\nEmail: {data.get('email') or 'не указан'}\n\nПосле отправки текст и контакты увидят администраторы."  # noqa: E501
                label, action = "Отправить вопрос", "f:submitquestion"
            self.send(
                uid,
                body,
                self.buttons(uid, (label, action), ("Отменить", "home")),
                data.get("photo_tokens"),
            )
        else:
            buttons = (
                self.buttons(uid, ("Пропустить", "f:skip"))
                if phase in ["p:url", "q:phone", "q:email"]
                else None
            )
            self.send(uid, prompts[phase], with_cancel(buttons))

    async def input(self, uid, e, s):
        phase, data = s["phase"], dict(s["data"])
        value = e.text.strip()
        if phase == "a:answer":
            if not value or len(value) > 3500 or e.photos or e.files or e.unsupported:
                self.send(
                    uid,
                    "Пришлите текст ответа, от 1 до 3500 символов.",
                    with_cancel(),
                )
                return
            qid = data["id"]
            question = await self.services.questions.get_question(qid)
            if question.answered:
                self.store.set_session(uid, "admin")
                self.send(
                    uid,
                    "Ответ на этот вопрос уже дан.",
                    self.buttons(uid, ("В кабинет", "a:home"))
                )
                return
            # Сохранение ответа только в сессии, пока администратор
            # не подтвердит отправку.
            self.store.set_session(
                uid,
                "a:answerpreview",
                {
                    "id": qid,
                    "answer": value
                }
            )
            self.send(
                uid,
                f"Проверьте ответ перед отправкой:\n\n{value}\n\n"
                f"Отправить ответ пользователю?",
                self.buttons(
                    uid,
                    ("✅ Сохранить и отправить", "a:saveanswer"),
                    ("❌ Отменить", "a:home")
                )
            )
            return
        if phase == "a:create_menu_section":
            if not value or len(value) > 200 or e.photos or e.files or e.unsupported:
                self.send(uid, "Пришлите название текстом от 1 до 200 символов", with_cancel())
                return
            self.store.set_session(uid, "a:create_menu_section_description", {"title": value})
            self.send(
                uid,
                "Введите описание раздела. До 3500 символов. Оно будет показано над списком "
                "материалов.",
                with_cancel(self.buttons(uid, ("Пропустить", "a:skip_section_description"))),
            )
            return
        if phase == "a:create_menu_section_description":
            if not value or len(value) > 3500 or e.photos or e.files or e.unsupported:
                self.send(
                    uid,
                    "Пришлите описание текстом от 1 до 3500 символов или нажмите «Пропустить».",
                    with_cancel(self.buttons(uid, ("Пропустить", "a:skip_section_description"))),
                )
                return
            self.section_preview(uid, {"title": data["title"], "description": value})
            return
        if phase in ("a:newblock:title", "a:newblock:body"):
            field = phase.rsplit(":", 1)[1]
            limit = 200 if field == "title" else 3500
            if not value or len(value) > limit or e.photos or e.files or e.unsupported:
                self.send(
                    uid,
                    f"Пришлите текст от 1 до {limit} символов.",
                    with_cancel(),
                )
                return
            data[field] = value
            if field == "title":
                self.store.set_session(uid, "a:newblock:body", data)
                self.send(
                    uid,
                    "Теперь введите описание нового раздела. До 3500 символов.",
                    with_cancel(),
                )
            else:
                self.store.set_session(uid, "a:newblock:preview", data)
                self.send(
                    uid,
                    f"Создать вложенный раздел?\n\n{data['title']}\n\n{value}",
                    self.buttons(
                        uid,
                        ("✅ Создать раздел", "a:save_new_block"),
                        ("❌ Отменить", "a:home"),
                    ),
                )
            return
        if phase.startswith("a:editinput:"):
            field = phase.split(":")[-1]
            if field == "photos":
                tokens = list(dict.fromkeys(e.photos))
                if not tokens or len(tokens) > PHOTOS_MAX or e.files:
                    self.send(
                        uid,
                        "Пришлите от 1 до 10 фотографий (именно как фото, не файлом).",
                        with_cancel(),
                    )
                    return
                data["changes"]["photo_tokens"] = tokens
            elif field == "url":
                if not value or len(value) > 500 or not valid_url(value):
                    self.send(
                        uid,
                        "Пришлите ссылку, которая начинается с https:// (до 500 символов).",
                        with_cancel(),
                    )
                    return
                data["changes"]["url"] = value
            else:
                if not value or len(value) > (200 if field == "title" else 3500):
                    self.send(
                        uid,
                        "Текст пустой или слишком длинный. Заголовок до 200, текст до \
3500 символов.",
                        with_cancel(),
                    )
                    return
                data["changes"][field] = value
            self.store.set_session(uid, "a:editpreview", data)
            changes = data["changes"]
            shown = str(
                changes.get("body")
                or changes.get("description")
                or changes.get("url")
                or changes.get("title", "Фотографии обновлены")
            )
            label = PROJECT_FIELD_LABELS.get(field) if data.get("kind") == "project" else None
            self.send(
                uid,
                "Предпросмотр изменений 👇\n\n" + (f"{label}:\n{shown}" if label else shown),
                self.buttons(uid, ("Сохранить", "a:save"), ("Отменить", "a:home")),
                data["changes"].get("photo_tokens"),
            )
            return
        if phase == "p:photos":
            tokens = list(dict.fromkeys(data["photo_tokens"] + e.photos))
            if not e.photos or e.files or len(tokens) > 10:
                self.send(
                    uid,
                    "Нужно не больше 10 фото всего. Этот набор не добавлен.",
                    with_cancel(self.buttons(uid, ("Готово", "f:photos"))),
                )
                return
            data["photo_tokens"] = tokens
            await self.advance(uid, phase, data)
            return
        fields = {
            "p:title": ("title", "p:description", 200),
            "p:description": ("description", "p:url", 3500),
            "p:url": ("url", "p:region_id", 500),
            "q:title": ("title", "q:text", 200),
            "q:text": ("text", "q:phone", 3500),
            "q:phone": ("phone", "q:email", 32),
            "q:email": ("email", "q:review", 254),
        }
        if phase not in fields:
            self.send(uid, "Выберите действие кнопкой.", with_cancel())
            return
        field, next_phase, limit = fields[phase]
        valid = bool(value) and len(value) <= limit and not (e.photos or e.files or e.unsupported)
        if field == "url":
            valid = valid and valid_url(value)
        if field == "phone":
            valid = valid and bool(re.fullmatch(r"\+?[\d ()-]{7,32}", value))
        if field == "email":
            valid = valid and bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value))
        if not valid:
            self.send(
                uid,
                "Не получилось принять данные. Проверьте формат и длину текста.",
                with_cancel(),
            )
            return
        data[field] = value
        await self.advance(uid, next_phase, data)

    async def form_action(self, uid, parts, s):
        action, phase, data = parts[0], s["phase"], dict(s["data"])
        if action == "refpage" and phase in [
            "p:region_id",
            "p:legal_form_id",
            "p:activity_kind_id",
            "p:stage_id",
        ]:
            self.store.set_session(uid, phase, data)
            await self.reference_page(uid, phase, int(parts[1]))
        elif action == "skip" and phase in ["p:url", "q:phone", "q:email"]:
            field = phase.split(":")[1]
            data[field] = None
            await self.advance(
                uid,
                {"p:url": "p:region_id", "q:phone": "q:email", "q:email": "q:review"}[phase],
                data,
            )
        elif action == "ref" and phase in [
            "p:region_id",
            "p:legal_form_id",
            "p:activity_kind_id",
            "p:stage_id",
        ]:
            method = {
                "p:region_id": "regions",
                "p:legal_form_id": "legal_forms",
                "p:activity_kind_id": "activity_kinds",
                "p:stage_id": "stages",
            }[phase]
            value = int(parts[1])
            if value not in [r.id for r in await getattr(self.services.references, method)()]:
                return
            data[phase.split(":")[1]] = value
            await self.advance(
                uid,
                {
                    "p:region_id": "p:legal_form_id",
                    "p:legal_form_id": "p:activity_kind_id",
                    "p:activity_kind_id": "p:stage_id",
                    "p:stage_id": "p:photos",
                }[phase],
                data,
            )
        elif action == "photos" and phase == "p:photos":
            await self.advance(uid, "p:review", data)
        elif (action, phase) in [("submitproject", "p:review"), ("submitquestion", "q:review")]:
            admins = await self.admin_ids()
            if not admins:
                self.send(
                    uid,
                    "Приём заявок пока не настроен: нет администратора. Попробуйте позже.",
                    self.back(),
                )
                return
            resource = "submit:" + s["nonce"]
            if not self.store.claim(resource, uid):
                self.send(uid, "Заявка уже отправлена или обрабатывается.", self.back())
                return
            try:
                if action == "submitproject":
                    item_id = await self.services.projects.submit(
                        ProjectCreateDTO(author_user_id=uid, **data)
                    )
                    title, callback = "🌱 Новый проект: " + data["title"], f"a:project:{item_id}"
                else:
                    item_id = await self.services.questions.ask(
                        QuestionCreateDTO(user_id=uid, **data)
                    )
                    title, callback = (
                        "💬 Новый вопрос: " + data["title"] + "\n\n" + data["text"],
                        f"a:answer:{item_id}",
                    )
            except Exception:
                # Заявка не сохранилась — разрешаем отправить её повторно.
                self.store.release_claim(resource)
                raise
            self.store.finish_claim(resource, item_id)
            self.store.set_session(uid)
            self.send(
                uid,
                "✅ Отправлено! Ответ придёт в этот чат."
                if action == "submitquestion"
                else "✅ Проект отправлен на проверку. Сообщим о решении здесь.",
                self.back(),
            )
            for admin in admins:
            # Глубокие ссылки во входящих сообщениях — это безопасные точки входа. При открытии \
                # генерируется новое действие привязки.
                self.send(
                    admin,
                    title,
                    keyboard(
                        (
                            "Открыть проект" if action == "submitproject" else "Ответить",
                            f"inbox:{callback}",
                        )
                    ),
                    admin_only=True,
                )

    async def admin_action(self, uid, parts, s):
        action = parts[0]
        if action == "home":
            await self.admin(uid)
        elif action == "pending":
            await self.projects(uid, int(parts[1]), True)
        elif action == "project":
            await self.project(uid, int(parts[1]), True)
        elif action in ["approve", "reject"]:
            pid = int(parts[1])
            p = await self.services.projects.get(pid)
            if p.moderation_status != "pending":
                self.send(uid, "Решение по проекту уже принято.", self.back())
                return
            self.store.set_session(uid, "a:confirm", {"id": pid, "decision": action})
            self.send(
                uid,
                f"{'Одобрить' if action == 'approve' else 'Отклонить'} проект «{p.title}»?",
                self.buttons(
                    uid,
                    ("Да, одобрить" if action == "approve" else "Да, отклонить", "a:decide"),
                    ("Отменить", "a:home"),
                ),
            )
        elif action == "decide" and s["phase"] == "a:confirm":
            pid, decision = s["data"]["id"], s["data"]["decision"]
            p = await self.services.projects.get(pid)
            if p.moderation_status != "pending" or not self.store.claim(f"moderate:{pid}", uid):
                self.send(uid, "Решение уже принято или сохраняется.", self.back())
                return
            try:
                await getattr(self.services.projects, decision)(uid, pid)
            except Exception:
                self.store.release_claim(f"moderate:{pid}")
                raise
            self.store.finish_claim(f"moderate:{pid}", decision)
            self.store.set_session(uid, "admin")
            self.send(
                p.author_user_id,
                f"{'✅ Одобрен' if decision == 'approve' else 'Прошёл проверку, но не одобрен'} проект «{p.title}».",  # noqa: E501
                self.back(),
            )
            self.send(uid, "✅ Решение сохранено.", self.buttons(uid, ("К списку", "a:pending:0")))
        elif action == "questions":
            page = int(parts[1])
            data = await self.services.questions.unanswered_questions(uid, page)
            self.store.set_session(uid, "a:questions")
            buttons = [(q.title, f"a:answer:{q.id}") for q in data.items]
            if page:
                buttons.append(back_button(f"a:questions:{page - 1}"))
            if (page + 1) * data.page_size < data.total:
                buttons.append(("Дальше →", f"a:questions:{page + 1}"))
            self.send(
                uid,
                "💬 Вопросы без ответа" if data.items else "✅ Все вопросы разобраны.",
                self.buttons(uid, *buttons, ("В кабинет", "a:home")),
            )
        elif action == "answer":
            q = await self.services.questions.get_question(int(parts[1]))
            if q.answered:
                self.send(uid, "Ответ уже дан.", self.back())
                return
            self.store.set_session(uid, "a:answer", {"id": q.id})
            self.send(
                uid,
                f"💬 {q.title}\n\n{q.text}\n\nТелефон: {q.phone or 'не указан'}\nEmail: {q.email or\
                    'не указан'}\n\nНапишите ответ одним сообщением.",
                with_cancel(),
            )
        elif action == "saveanswer" and s["phase"] == "a:answerpreview":
            qid = s["data"]["id"]
            answer_text = s["data"]["answer"]
            resource = f"answer:{qid}"

            # Защита от повторного сохранения.
            if not self.store.claim(resource, uid):
                self.send(
                    uid,
                    "Ответ уже отправлен или обрабатывается.",
                    self.buttons(uid, ("В кабинет", "a:home"))
                )
                return

            try:
                question = await self.services.questions.get_question(qid)

                if question.answered:
                    self.store.release_claim(resource)
                    self.store.set_session(uid, "admin")
                    self.send(
                        uid,
                        "Ответ на этот вопрос уже был дан.",
                        self.buttons(uid, ("В кабинет", "a:home"))
                    )
                    return

                # Сохраняем ответ в базе данных.
                await self.services.questions.answer(
                    uid,
                    qid,
                    answer_text
                )

            except Exception:
                self.store.release_claim(resource)
                raise

            # Отмечаем операцию завершённой.
            self.store.finish_claim(resource, "answered")

            # Возвращаем администратора в кабинет.
            self.store.set_session(uid, "admin")

            # Отправляем ответ автору вопроса.
            self.send(
                question.user_id,
                f"💬 Ответ на ваш вопрос «{question.title}»:\n\n"
                f"{answer_text}",
                self.back()
            )

            # Уведомляем администраторов.
            for admin in await self.admin_ids():
                self.send(
                    admin,
                    f"✅ Ответ на вопрос «{question.title}» уже дан.",
                    keyboard(("В кабинет", "inbox:admin")),
                    admin_only=True
                )

            self.send(
                uid,
                "✅ Ответ успешно сохранён и отправлен пользователю.",
                self.buttons(uid, ("В кабинет", "a:home"))
            )
        elif action == "edit_menu":
            self.store.set_session(uid, "a:edit_menu")
            sections = await self.services.menu.main_menu()
            self.send(
                uid,
                "✏️ Какой раздел меню изменить?",
                self.buttons(
                    uid,
                    *[
                        (x.title, f"a:editsection:{x.id}")
                        for x in sections
                        if x.kind in (MenuKind.CONTENT, MenuKind.MY_REGION)
                    ],
                    ("➕ Добавить раздел меню ➕", "a:create_menu_section"),
                    ("В кабинет", "a:home")
                ),
            )
        elif action == "create_menu_section":
            self.store.set_session(uid, "a:create_menu_section")
            self.send(uid, "Введите название нового раздела меню. До 200 символов.", with_cancel())
        elif (
            action == "skip_section_description"
            and s["phase"] == "a:create_menu_section_description"
        ):
            self.section_preview(uid, {"title": s["data"]["title"]})
        elif action == "save_menu_section" and s["phase"] == "a:create_menu_section_preview":
            await self.services.menu.create_menu_section(
                uid,
                SectionCreateDTO(
                    title=s["data"]["title"], description=s["data"].get("description")
                ),
            )
            self.store.set_session(uid, "admin")
            self.send(uid, "✅ Раздел создан", self.buttons(uid, ("В кабинет", "a:home")))
        elif action == "editsection":
            sid, page = int(parts[1]), int(parts[2]) if len(parts) > 2 else 0
            sections = await self.services.menu.main_menu()
            if any(x.id == sid and x.kind == MenuKind.MY_REGION for x in sections):
                # В «Возможностях в моём регионе» сначала выбирается регион.
                await self.edit_regions(uid, sid)
            else:
                await self.blocks(uid, sid, page, edit=True)
        elif action == "editregions":
            await self.edit_regions(uid, int(parts[1]), int(parts[2]))
        elif action == "editregion":
            await self.edit_region_blocks(
                uid, int(parts[1]), int(parts[2]), int(parts[3]) if len(parts) > 3 else 0
            )
        elif action == "add_region_block":
            sid, rid = int(parts[1]), int(parts[2])
            sections = await self.services.menu.main_menu()
            regions = await self.services.references.regions()
            region = next((r for r in regions if r.id == rid), None)
            if region is None or not any(
                x.id == sid and x.kind == MenuKind.MY_REGION for x in sections
            ):
                self.send(
                    uid,
                    "В этот регион нельзя добавить раздел.",
                    self.buttons(uid, ("К разделам", "a:edit_menu")),
                )
                return
            self.store.set_session(
                uid,
                "a:newblock:title",
                {
                    "section_id": sid,
                    "region_id": rid,
                    "list_target": f"a:editregion:{sid}:{rid}:0",
                },
            )
            self.send(
                uid,
                f"Введите название нового раздела для региона «{region.name}». До 200 символов.",
                with_cancel(),
            )
        elif action == "edit_section_title":
            sid = int(parts[1])
            if sid not in [x.id for x in await self.services.menu.main_menu()]:
                return
            self.store.set_session(
                uid,
                "a:editinput:title",
                {"kind": "section", "id": sid, "changes": {}},
            )
            self.send(uid, "Напишите новое название раздела. До 200 символов.", with_cancel())
        elif action in ("edit_section_description", "clear_section_description"):
            sid = int(parts[1])
            sections = await self.services.menu.main_menu()
            if not any(
                x.id == sid and x.kind in (MenuKind.CONTENT, MenuKind.MY_REGION) for x in sections
            ):
                self.send(
                    uid,
                    "У этого раздела нельзя изменить описание.",
                    self.buttons(uid, ("К разделам", "a:edit_menu")),
                )
                return
            if action == "edit_section_description":
                self.store.set_session(
                    uid, "a:editinput:description", {"kind": "section", "id": sid, "changes": {}}
                )
                self.send(
                    uid,
                    "Напишите новое описание раздела. До 3500 символов.",
                    with_cancel(),
                )
            else:
                # Пустая строка при сохранении снимает описание.
                self.store.set_session(
                    uid,
                    "a:editpreview",
                    {"kind": "section", "id": sid, "changes": {"description": ""}},
                )
                self.send(
                    uid,
                    "Описание раздела будет удалено. Над списком материалов вернётся "
                    "стандартная подпись.",
                    self.buttons(uid, ("Сохранить", "a:save"), ("Отменить", "a:home")),
                )
        elif action == "delete_section":
            sid = int(parts[1])
            section = next(
                (x for x in await self.services.menu.main_menu()
                if x.id == sid and x.kind == MenuKind.CONTENT),
                None,
            )
            if not section:
                self.send(uid, "Этот раздел удалить нельзя или он уже удалён.",
                    self.buttons(uid, ("К разделам", "a:edit_menu")))
                return
            self.store.set_session(
                uid,
                "a:delete_section_confirm",
                {"id": sid, "title": section.title}
            )
            self.send(
                uid,
                f"⚠️ Удалить раздел «{section.title}»? Это действие нельзя отменить.",
                self.buttons(uid, ("Да, удалить", "a:delete_section_do"), ("Отменить", "a:edit_menu")),
            )
        elif action == "delete_section_do" and s["phase"] == "a:delete_section_confirm":
            sid, title = s["data"]["id"], s["data"]["title"]
            resource = f"delsection:{sid}"
            if not self.store.claim(resource, uid):
                self.send(uid, "Раздел уже удаляется или удалён.",
                        self.buttons(uid, ("В кабинет", "a:home")))
                return
            try:
                await self.services.menu.delete_section(uid, sid)
            except Exception:
                self.store.release_claim(resource)
                raise
            self.store.finish_claim(resource, "deleted")
            self.store.set_session(uid, "admin")
            self.send(uid, f"✅ Раздел «{title}» удалён.", self.buttons(uid, ("В кабинет", "a:home")))
        elif action in ("add_nested_section", "add_nested_block"):
            item_id = int(parts[1])
            if action == "add_nested_section":
                # Блок кладётся прямо в раздел меню; системные разделы блоков не содержат.
                sections = await self.services.menu.main_menu()
                if not any(x.id == item_id and x.kind == MenuKind.CONTENT for x in sections):
                    self.send(
                        uid,
                        "В этот раздел нельзя добавить вложенный раздел.",
                        self.buttons(uid, ("К разделам", "a:edit_menu")),
                    )
                    return
                target = {"section_id": item_id, "list_target": f"a:editsection:{item_id}:0"}
            else:
                await self.services.menu.block_for_edit(uid, item_id)
                target = {"parent_block_id": item_id, "list_target": f"a:editchildren:{item_id}:0"}
            self.store.set_session(uid, "a:newblock:title", target)
            self.send(
                uid,
                "Введите название нового вложенного раздела. До 200 символов.",
                with_cancel(),
            )
        elif action == "save_new_block" and s["phase"] == "a:newblock:preview":
            data = s["data"]
            resource = "newblock:" + s["nonce"]
            # Защита от повторного нажатия: на одно подтверждение создаётся один раздел.
            if not self.store.claim(resource, uid):
                self.send(
                    uid,
                    "Раздел уже создан или создаётся.",
                    self.buttons(uid, ("В кабинет", "a:home")),
                )
                return
            try:
                new_id = await self.services.menu.create_block(
                    uid,
                    BlockCreateDTO(
                        section_id=data.get("section_id"),
                        parent_block_id=data.get("parent_block_id"),
                        region_id=data.get("region_id"),
                        title=data["title"],
                        body=data["body"],
                    ),
                )
            except Exception:
                self.store.release_claim(resource)
                raise
            self.store.finish_claim(resource, new_id)
            self.store.set_session(uid, "admin")
            self.send(
                uid,
                f"✅ Раздел «{data['title']}» создан.",
                self.buttons(
                    uid,
                    ("Открыть раздел", f"a:editblock:{new_id}"),
                    ("К списку", data.get("list_target") or "a:home"),
                    ("В кабинет", "a:home"),
                ),
            )
        elif action == "editchildren":
            await self.edit_children(uid, int(parts[1]), int(parts[2]) if len(parts) > 2 else 0)
        elif action == "editblock":
            item_id = int(parts[1])
            block = await self.services.menu.block_for_edit(uid, item_id)
            self.store.set_session(
                uid,
                "a:edit",
                {
                    "kind": "block",
                    "id": item_id,
                    "changes": {},
                },
            )
            buttons = [
                ("Изменить заголовок", "a:field:title"),
                ("Изменить текст", "a:field:body"),
                ("Заменить фото", "a:field:photos"),
                ("Убрать фото", "a:clear_photo"),
            ]
            if block.children_count:
                label = f"📂 Вложенные разделы ({block.children_count})"
                buttons.append((label, f"a:editchildren:{item_id}:0"))
            buttons += [
                ("➕ Добавить вложенный раздел ➕", f"a:add_nested_block:{item_id}"),
                ("⚠️ Удалить блок ⚠️", f"a:delete_block:{item_id}"),
                back_button(await self.edit_list_target(block)),
                ("Отменить", "a:home"),
            ]
            self.send(
                uid,
                f"✏️ «{block.title}»\n"
                f"Вложенных разделов: {block.children_count}\n\n"
                "Что изменить? Изменения появятся после подтверждения.",
                self.buttons(uid, *buttons),
            )
        elif action == "delete_block":
            bid = int(parts[1])
            block = await self.services.menu.block_for_edit(uid, bid)
            nested = await self.services.menu.nested_blocks_count(bid)
            self.store.set_session(
                uid,
                "a:delete_block_confirm",
                {
                    "id": bid,
                    "title": block.title,
                    "nested": nested,
                    "list_target": await self.edit_list_target(block),
                },
            )
            consequence = (
                f"Вместе с ним будут удалены все вложенные разделы: {nested}."
                if nested
                else "Вложенных разделов нет."
            )
            self.send(
                uid,
                f"⚠️ Удалить раздел «{block.title}»?\n{consequence}\n"
                "Это действие нельзя отменить.",
                self.buttons(
                    uid,
                    ("Да, удалить", "a:delete_block_do"),
                    ("Отменить", f"a:editblock:{bid}"),
                ),
            )
        elif action == "delete_block_do" and s["phase"] == "a:delete_block_confirm":
            data = s["data"]
            bid, title = data["id"], data["title"]
            resource = f"delblock:{bid}"
            if not self.store.claim(resource, uid):
                self.send(
                    uid,
                    "Раздел уже удаляется или удалён.",
                    self.buttons(uid, ("В кабинет", "a:home")),
                )
                return
            try:
                await self.services.menu.delete_block(uid, bid)
            except Exception:
                self.store.release_claim(resource)
                raise
            self.store.finish_claim(resource, "deleted")
            self.store.set_session(uid, "admin")
            nested_note = f" и вложенные ({data['nested']})" if data["nested"] else ""
            self.send(
                uid,
                f"✅ Раздел «{title}»{nested_note} удалён.",
                self.buttons(
                    uid, ("К списку", data.get("list_target") or "a:home"), ("В кабинет", "a:home")
                ),
            )
        elif (
            action == "field"
            and s["phase"] == "a:edit"
            and parts[1] in EDITABLE_FIELDS.get(s["data"].get("kind"), ())
        ):
            field = parts[1]
            self.store.set_session(uid, "a:editinput:" + field, s["data"])
            if s["data"]["kind"] == "project":
                prompt = PROJECT_FIELD_PROMPTS[field]
            else:
                prompt = (
                    "Пришлите новое содержимое.\n"
                    "Фото отправляйте как изображения (до 10). "
                    "Текст до 3500, заголовок до 200 символов."
                )
            self.send(uid, prompt, with_cancel())
        elif action == "approved":
            await self.approved_admin(uid, int(parts[1]))
        elif action == "editproject":
            await self.edit_project(uid, int(parts[1]))
        elif (
            action == "clear_project_url"
            and s["phase"] == "a:edit"
            and s["data"].get("kind") == "project"
        ):
            data = s["data"]
            data["changes"] = {"url": ""}
            self.store.set_session(uid, "a:editpreview", data)
            self.send(
                uid,
                "Ссылка на проект будет удалена.",
                self.buttons(uid, ("Сохранить", "a:save"), ("Отменить", "a:home")),
            )
        elif (
            action in ("pickref", "setref")
            and s["phase"] == "a:edit"
            and s["data"].get("kind") == "project"
            and parts[1] in PROJECT_REFS
        ):
            key, method, label = PROJECT_REFS[parts[1]]
            items = await getattr(self.services.references, method)()
            pid = s["data"]["id"]
            if action == "pickref":
                page = int(parts[2]) if len(parts) > 2 else 0
                if page < 0 or page * PAGE_SIZE >= max(len(items), 1):
                    page = 0
                buttons = self.reference_buttons(
                    items, page, f"a:setref:{parts[1]}", f"a:pickref:{parts[1]}"
                )
                self.send(
                    uid,
                    f"{label}: выберите новое значение.",
                    self.buttons(uid, *buttons, back_button(f"a:editproject:{pid}")),
                )
            else:
                item = next((x for x in items if x.id == int(parts[2])), None)
                if item is None:
                    self.send(
                        uid,
                        "Такого значения нет в справочнике.",
                        self.buttons(uid, back_button(f"a:editproject:{pid}")),
                    )
                    return
                data = s["data"]
                data["changes"] = {key: item.id}
                self.store.set_session(uid, "a:editpreview", data)
                self.send(
                    uid,
                    f"Предпросмотр изменений 👇\n\n{label}: {item.name}",
                    self.buttons(uid, ("Сохранить", "a:save"), ("Отменить", "a:home")),
                )
        elif action == "delete_project":
            pid = int(parts[1])
            p = await self.services.projects.get(pid)
            self.store.set_session(
                uid, "a:delete_project_confirm", {"id": pid, "title": p.title}
            )
            self.send(
                uid,
                f"⚠️ Удалить проект «{p.title}»?\n"
                "Он пропадёт из списка одобренных проектов вместе с фотографиями.\n"
                "Это действие нельзя отменить.",
                self.buttons(
                    uid,
                    ("Да, удалить", "a:delete_project_do"),
                    ("Отменить", f"a:editproject:{pid}"),
                ),
            )
        elif action == "delete_project_do" and s["phase"] == "a:delete_project_confirm":
            pid, title = s["data"]["id"], s["data"]["title"]
            resource = f"delproject:{pid}"
            # Защита от повторного нажатия: проект удаляется один раз.
            if not self.store.claim(resource, uid):
                self.send(
                    uid,
                    "Проект уже удаляется или удалён.",
                    self.buttons(uid, ("К списку", "a:approved:0")),
                )
                return
            try:
                await self.services.projects.delete(uid, pid)
            except Exception:
                self.store.release_claim(resource)
                raise
            self.store.finish_claim(resource, "deleted")
            self.store.set_session(uid, "admin")
            self.send(
                uid,
                f"✅ Проект «{title}» удалён.",
                self.buttons(uid, ("К списку", "a:approved:0"), ("В кабинет", "a:home")),
            )
        elif action == "clear_photo" and s["phase"] == "a:edit":
            data = s["data"]
            data["changes"] = {"photo_tokens": []}
            self.store.set_session(uid, "a:editpreview", data)
            self.send(
                uid,
                "Убрать фото у этого материала?",
                self.buttons(uid, ("Сохранить", "a:save"), ("Отменить", "a:home")),
            )
        elif action == "delete_menu_section" and s["phase"] == "a:edit":
            data = s["data"]
            self.send(
                uid,
                f"Удалить блок меню \"{data}\"",
                self.buttons(uid, ("Удалить", "a:delete_menu_section"), ("Отменить", "a:home")),
            )
        elif action == "save" and s["phase"] == "a:editpreview":
            edited = s["data"]
            await self.save_edit(uid, edited)
            self.store.set_session(uid, "admin")
            rows = [("В кабинет", "a:home")]
            if edited["kind"] == "project":
                rows = [
                    ("К проекту", f"a:editproject:{edited['id']}"),
                    ("К списку", "a:approved:0"),
                    *rows,
                ]
            self.send(uid, "✅ Сохранено.", self.buttons(uid, *rows))

    def section_preview(self, uid, data):
        """Предпросмотр нового раздела меню перед сохранением."""
        self.store.set_session(uid, "a:create_menu_section_preview", data)
        text = f"Создать новый раздел меню?\n\n{data['title']}"
        if data.get("description"):
            text += f"\n\n📝 Описание:\n{data['description']}"
        self.send(
            uid,
            text,
            self.buttons(
                uid,
                ("✅ Сохранить новый раздел меню", "a:save_menu_section"),
                ("❌ Отменить", "a:home"),
            ),
        )

    async def edit_list_target(self, block):
        """Куда возвращает «Назад»/«К списку» из блока: к списку соседей этого блока."""
        if block.parent_block_id is not None:
            return f"a:editchildren:{block.parent_block_id}:0"
        sections = await self.services.menu.main_menu()
        if any(x.id == block.section_id and x.kind == MenuKind.MY_REGION for x in sections):
            # Корневые блоки «Возможностей в моём регионе» лежат в списке своего региона.
            return f"a:editregion:{block.section_id}:{block.region_id or 0}:0"
        return f"a:editsection:{block.section_id}:0"

    async def edit_children(self, uid, bid, page):
        """Список блоков, вложенных в блок bid (режим редактирования)."""
        parent = await self.services.menu.block_for_edit(uid, bid)
        data = await self.services.menu.child_blocks(bid, page)
        buttons = [(b.title, f"a:editblock:{b.id}") for b in data.items]
        if page:
            buttons.append(("← Предыдущие", f"a:editchildren:{bid}:{page - 1}"))
        if (page + 1) * data.page_size < data.total:
            buttons.append(("Следующие →", f"a:editchildren:{bid}:{page + 1}"))
        buttons.append(back_button(f"a:editblock:{bid}"))
        self.store.set_session(uid, "a:editlist")
        self.send(
            uid,
            f"📂 Вложенные разделы «{parent.title}»"
            if data.items
            else f"В разделе «{parent.title}» пока нет вложенных разделов.",
            self.buttons(uid, *buttons),
        )

    async def save_edit(self, uid, d) -> None:
        """Сохраняет правку целиком через MenuService (тексты и токены фото — в бизнес-БД)."""
        changes = d["changes"]
        if d["kind"] == "project":
            await self.services.projects.update_project(
                uid,
                ProjectUpdateDTO(
                    id=d["id"],
                    title=changes.get("title"),
                    description=changes.get("description"),
                    url=changes.get("url"),
                    region_id=changes.get("region_id"),
                    legal_form_id=changes.get("legal_form_id"),
                    activity_kind_id=changes.get("activity_kind_id"),
                    stage_id=changes.get("stage_id"),
                    photo_tokens=changes.get("photo_tokens"),
                ),
            )
            return
        if d["kind"] == "section":
            await self.services.menu.update_section(
                uid,
                SectionUpdateDTO(
                    id=d["id"], title=changes.get("title"), description=changes.get("description")
                ),
            )
            return
        fields = {k: v for k, v in changes.items() if k in ("title", "body", "photo_tokens")}
        if fields:
            await self.services.menu.update_block(uid, BlockUpdateDTO(id=d["id"], **fields))
