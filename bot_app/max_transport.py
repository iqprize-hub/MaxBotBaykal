"""MAX SDK boundary. Business flows remain testable without a bot token."""

import logging

from maxapi import Dispatcher, Router
from maxapi.enums.upload_type import UploadType
from maxapi.methods.types.getted_updates import process_update_webhook
from maxapi.types import CallbackButton, LinkButton
from maxapi.types.attachments.upload import AttachmentPayload, AttachmentUpload
from maxapi.utils.inline_keyboard import InlineKeyboardBuilder

from .domain import Incoming, valid_url


class MaxTransport:
    def __init__(self, bot):
        self.bot = bot

    async def delete(self, mid):
        """Удаляет сообщение бота (MAX: не более 2 удалений в секунду в одном диалоге)."""
        await self.bot.delete_message(mid)

    @staticmethod
    def _mid(result):
        body = getattr(getattr(result, "message", None), "body", None)
        return getattr(body, "mid", None)

    async def send(self, target, body):
        """Отправляет экран и возвращает id всех созданных сообщений (альбомы + текст)."""
        mids = []
        media: list[AttachmentUpload] = []
        for token in body.get("photos") or []:
            media.append(
                AttachmentUpload(
                    type=UploadType.IMAGE,
                    payload=AttachmentPayload(token=token),
                )
            )
        # Сохраняйте навигацию после просмотра всего альбома, никогда не превышайте 10 вложений.
        for offset in range(0, len(media), 10):
            result = await self.bot.send_message(
                user_id=target, attachments=media[offset : offset + 10]
            )
            mids.append(self._mid(result))
        builder = InlineKeyboardBuilder()
        for row in body.get("buttons") or []:
            buttons = []
            for b in row:
                if "callback" in b:
                    buttons.append(CallbackButton(text=b["text"][:120], payload=b["callback"]))
                elif valid_url(b.get("url", "")):
                    buttons.append(LinkButton(text=b["text"][:120], url=b["url"]))
            if buttons:
                builder.row(*buttons)
        text = body.get("text") or "Выберите действие"
        chunks = [text[i : i + 3500] for i in range(0, len(text), 3500)]
        for i, chunk in enumerate(chunks):
            attachments = (
                [builder.as_markup()] if i == len(chunks) - 1 and any(builder.payload) else None
            )
            result = await self.bot.send_message(
                user_id=target, text=chunk, attachments=attachments, disable_link_preview=True
            )
            mids.append(self._mid(result))
        return [mid for mid in mids if mid]


def build_dispatcher(application, bot):
    dp, router = Dispatcher(use_create_task=False), Router()

    @router.bot_started()
    async def started(event):
        if event.user.is_bot:
            return
        await application.handle(
            Incoming(
                event.user.user_id, f"start:{event.user.user_id}:{event.timestamp}", text="/start"
            )
        )

    @router.message_created()
    async def created(event):
        m = event.message
        if not m.sender or m.sender.is_bot or not m.body:
            return
        photos, files, unsupported = [], [], False
        for attachment in m.body.attachments or []:
            token = getattr(attachment.payload, "token", None)
            if attachment.type == "image" and token:
                photos.append(token)
            elif attachment.type == "file" and token:
                files.append(token)
            elif attachment.type in ("link",):
                continue
            else:
                unsupported = True
        await application.handle(
            Incoming(
                m.sender.user_id,
                "message:" + m.body.mid,
                text=m.body.text or "",
                photos=photos,
                files=files,
                private=m.recipient.chat_type == "dialog",
                unsupported=unsupported,
            )
        )

    @router.message_callback()
    async def callback(event):
        if event.callback.user.is_bot:
            return
        try:
            await bot.send_callback(event.callback.callback_id)
        except Exception as exc:
            logging.getLogger(__name__).warning("Callback acknowledgement: %s", type(exc).__name__)
        if event.message is None:
            return
        await application.handle(
            Incoming(
                event.callback.user.user_id,
                "callback:" + event.callback.callback_id,
                callback=event.callback.payload or "",
                private=event.message.recipient.chat_type == "dialog",
                source_mid=getattr(event.message.body, "mid", "") or "",
            )
        )

    dp.include_routers(router)
    return dp


async def dispatch_raw(dp, data, bot):
    event = await process_update_webhook(event_json=data, bot=bot)
    if event is None:
        raise ValueError("Invalid MAX update")
    await dp.handle(event)
