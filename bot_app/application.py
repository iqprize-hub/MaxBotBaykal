import asyncio
import json
import logging
import re

from dto import (
    BlockUpdateDTO,
    MenuKind,
    ProjectCreateDTO,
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

from .domain import PAGE_SIZE, Services, keyboard, message, valid_url

log = logging.getLogger(__name__)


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
    def __init__(self, services: Services, store, transport):
        self.services, self.store, self.transport = services, store, transport
        self.locks = {}
        self.delivery_lock = asyncio.Lock()

    async def admin_ids(self):
        await self.services.admin.reload()
        return self.services.admin.ids()

    def send(self, uid, text, buttons=None, photos=None, admin_only=False):
        body = message(text, buttons, photos)
        body["admin_only"] = admin_only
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
                    await self.transport.send(row["target"], body)
                except Exception as exc:
                    # Never repeat an ambiguous send: the server may have accepted it.
                    status = "failed" if getattr(exc, "definite", False) else "uncertain"
                    self.store.delivery_status(row["id"], status)
                    log.warning("Delivery %s: %s (%s)", row["id"], status, type(exc).__name__)
                else:
                    self.store.delivery_status(row["id"], "sent")

    async def handle(self, event):
        async with self.locks.setdefault(event.user_id, asyncio.Lock()):
            if not event.private or not self.store.begin_event(event.event_id):
                return
            try:
                await self.route(event)
            except Exception as exc:
                if isinstance(exc, ServiceError):
                    log.warning("Event failed: %s: %s", type(exc).__name__, exc)
                else:
                    log.exception("Event failed")
                self.send(event.user_id, user_error_text(exc), self.back())
            await self.flush()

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

    async def admin(self, uid):
        self.store.set_session(uid, "admin")
        self.send(
            uid,
            "🛠 Кабинет администратора\nВыберите, с чем поработаем.",
            self.buttons(
                uid,
                ("Проекты на проверке", "a:pending:0"),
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
        if e.text in ["/start", "/menu", "/cancel"] or raw == "home":
            await self.home(uid)
            return
        if e.text == "/admin":
            await self.admin(uid)
            return
        if e.text == "/help":
            self.send(
                uid,
                "Выбирайте раздел кнопками. /cancel отменяет анкету, /start открывает меню. Фото отправляйте именно как фото, а не как файл.",  # noqa: E501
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
                    "💬 На какую тему ваш вопрос? Напишите короткий заголовок.\n/cancel - отменить",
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
        elif action == "newproject":
            self.store.set_session(uid, "p:title", {"photo_tokens": []})
            self.send(uid, "🌱 Как называется ваш проект?\nДо 200 символов. /cancel - отменить")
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
        self.send(uid, "📍 Выберите регион", keyboard(*buttons, ("В меню", "home")))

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
            buttons.append(("← Назад", f"{page_prefix}:{page - 1}"))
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
            self.buttons(uid, *self.reference_buttons(items, page, "f:ref", "f:refpage")),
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
            buttons.append(("← Назад", f"{base}:{page - 1}"))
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
            # Переименовывать можно только обычные разделы: системные защищены MenuService.
            sections = await self.services.menu.main_menu()
            if any(x.id == sid and x.kind == MenuKind.CONTENT for x in sections):
                buttons.append(("Название раздела", f"a:edit_section_title:{sid}"))
                buttons.append(("⚠️ Удалить блок меню ⚠️", f"a:delete_section:{sid}"))
            self.store.set_session(uid, "a:editlist")
            self.send(
                uid,
                "✏️ Выберите материал для редактирования",
                self.buttons(uid, *buttons, ("К разделам", "a:edit_menu")),
            )
        else:
            self.send(
                uid,
                "📚 Выберите материал" if data.items else "Материалов пока нет.",
                keyboard(*buttons, ("В меню", "home")),
            )

    async def block(self, uid, bid):
        item = await self.services.menu.block_detail(bid)
        # Третий уровень меню: дальше кнопок-разделов нет, только ссылка на источник и «назад».
        buttons = []
        if item.source_url and valid_url(item.source_url):
            buttons.append([{"text": "Открыть источник", "url": item.source_url}])
        buttons.extend(self.back())
        self.send(uid, f"{item.title}\n\n{item.body}", buttons, item.photo_tokens)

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
            buttons.append(("← Назад", f"{base}:{page - 1}"))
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
                self.buttons(uid, ("Готово", "f:photos")),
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
            self.send(uid, prompts[phase] + "\n/cancel - отменить", buttons)

    async def input(self, uid, e, s):
        phase, data = s["phase"], dict(s["data"])
        value = e.text.strip()
        if phase == "a:answer":
            if not value or len(value) > 3500 or e.photos or e.files or e.unsupported:
                self.send(
                    uid,
                    "Пришлите текст ответа, от 1 до 3500 символов."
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
                self.send(uid, "Пришлите название текстом от 1 до 200 символов")
                return
            self.store.set_session(uid, "a:create_menu_section_preview", {"title": value})
            self.send(
                uid,
                f"Создать новый раздел меню?\n\n{value}",
                self.buttons(
                    uid,
                    ("✅ Сохранить новый раздел меню", "a:save_menu_section"),
                    ("❌ Отменить", "a:home")
                )
            )
            return
        if phase.startswith("a:editinput:"):
            field = phase.split(":")[-1]
            if field == "photos":
                tokens = list(dict.fromkeys(e.photos))
                if not tokens or len(tokens) > PHOTOS_MAX or e.files:
                    self.send(uid, "Пришлите от 1 до 10 фотографий (именно как фото, не файлом).")
                    return
                data["changes"]["photo_tokens"] = tokens
            else:
                if not value or len(value) > (200 if field == "title" else 3500):
                    self.send(
                        uid,
                        "Текст пустой или слишком длинный. Заголовок до 200, текст до \
3500 символов.",
                    )
                    return
                data["changes"][field] = value
            self.store.set_session(uid, "a:editpreview", data)
            self.send(
                uid,
                "Предпросмотр изменений 👇\n\n"
                + str(
                    data["changes"].get(
                        "body", data["changes"].get("title", "Фотографии обновлены")
                    )
                ),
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
                    self.buttons(uid, ("Готово", "f:photos")),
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
            self.send(uid, "Выберите действие кнопкой или нажмите /cancel.")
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
                "Не получилось принять данные. Проверьте формат и длину текста. /cancel\
                    - отменить.",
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
                buttons.append(("← Назад", f"a:questions:{page - 1}"))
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
                    'не указан'}\n\nНапишите ответ одним сообщением. /cancel - отменить",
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
                "✏️ Какой раздел изменить?",
                self.buttons(
                    uid,
                    *[
                        (x.title, f"a:editsection:{x.id}")
                        for x in sections
                        if x.kind in (MenuKind.CONTENT, MenuKind.MY_REGION)
                    ],
                    ("==Добавить раздел меню==", "a:create_menu_section"),
                    ("В кабинет", "a:home")
                ),
            )
        elif action == "create_menu_section":
            self.store.set_session(uid, "a:create_menu_section")
            self.send(uid, "Введите название нового раздела меню. До 200 символов. \
cancel- отменить")
        elif action == "save_menu_section" and s["phase"] == "a:create_menu_section_preview":
            await self.services.menu.create_section(uid, SectionCreateDTO(title=s["data"]["title"]))
            self.store.set_session(uid, "admin")
            self.send(uid, "✅ Раздел создан", self.buttons(uid, ("В кабинет", "a:home")))
        elif action == "editsection":
            await self.blocks(uid, int(parts[1]), int(parts[2]) if len(parts) > 2 else 0, edit=True)
        elif action == "edit_section_title":
            sid = int(parts[1])
            if sid not in [x.id for x in await self.services.menu.main_menu()]:
                return
            self.store.set_session(
                uid,
                "a:editinput:title",
                {"kind": "section", "id": sid, "changes": {}},
            )
            self.send(uid, "Напишите новое название раздела. До 200 символов. /cancel - отменить")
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
        elif action == "editblock":
            item_id = int(parts[1])
            await self.services.menu.block_detail(item_id)
            self.store.set_session(
                uid,
                "a:edit",
                {
                    "kind": "block",
                    "id": item_id,
                    "changes": {},
                },
            )
            self.send(
                uid,
                "Что изменить? Изменения появятся после подтверждения.",
                self.buttons(
                    uid,
                    ("Изменить заголовок", "a:field:title"),
                    ("Изменить текст", "a:field:body"),
                    ("Заменить фото", "a:field:photos"),
                    ("Убрать фото", "a:clear_photo"),
                    ("Отменить", "a:home"),
                ),
            )
        elif (
            action == "field" and s["phase"] == "a:edit" and parts[1] in ["title", "body", "photos"]
        ):
            field = parts[1]
            self.store.set_session(uid, "a:editinput:" + field, s["data"])
            self.send(
                uid,
                "Пришлите новое содержимое.\n"
                "Фото отправляйте как изображения (до 10). Текст до 3500, заголовок до 200 символов."  # noqa: E501
                "\n/cancel - отменить",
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
            await self.save_edit(uid, s["data"])
            self.store.set_session(uid, "admin")
            self.send(uid, "✅ Сохранено.", self.buttons(uid, ("В кабинет", "a:home")))

    async def save_edit(self, uid, d) -> None:
        """Сохраняет правку целиком через MenuService (тексты и токены фото — в бизнес-БД)."""
        changes = d["changes"]
        if d["kind"] == "section":
            await self.services.menu.update_section(
                uid, SectionUpdateDTO(id=d["id"], title=changes["title"])
            )
            return
        fields = {k: v for k, v in changes.items() if k in ("title", "body", "photo_tokens")}
        if fields:
            await self.services.menu.update_block(uid, BlockUpdateDTO(id=d["id"], **fields))
