"""Запуск бота: общая сборка и два способа получения обновлений."""

import asyncio
import logging
import signal
import time
from contextlib import suppress

from maxapi import Bot
from maxapi.enums.update import UpdateType

from db import Database

from .application import Application
from .config import Settings
from .container import build_services, seed_demo
from .max_transport import MaxTransport, build_dispatcher
from .storage import Store

log = logging.getLogger(__name__)

UPDATE_TYPES = [UpdateType.BOT_STARTED, UpdateType.MESSAGE_CREATED, UpdateType.MESSAGE_CALLBACK]
DELIVERY_INTERVAL = 2
PURGE_INTERVAL = 3600  # как часто чистить устаревшие служебные записи (секунды)


async def run_polling(bot: Bot, dp, settings: Settings) -> None:
    """Long polling. Пока есть подписка на webhook, MAX не отдаёт обновления через polling."""
    subscriptions = await bot.get_subscriptions()
    if subscriptions and subscriptions.subscriptions:
        if not settings.drop_webhook:
            raise SystemExit(
                "У бота уже есть подписка на webhook, поэтому polling не получит обновления. "
                "Ничего не изменено. Запустите с --drop-webhook (или DROP_WEBHOOK=1), "
                "чтобы удалить подписку, либо используйте --mode webhook."
            )
        await bot.delete_webhook()
        log.info("Подписки на webhook удалены, запускаю polling")
    log.info("Запуск в режиме long polling")
    await dp.start_polling(bot)


async def run_webhook(bot: Bot, dp, settings: Settings) -> None:
    """Webhook: поднимает HTTP-сервер и, если задан WEBHOOK_URL, подписывает бота на обновления."""
    if settings.webhook_url:
        await bot.subscribe_webhook(
            url=settings.webhook_url,
            update_types=UPDATE_TYPES,
            secret=settings.webhook_secret,
        )
        log.info("Бот подписан на webhook: %s", settings.webhook_url)
    else:
        log.warning("WEBHOOK_URL не задан: подписку на webhook нужно создать вручную")
    log.info(
        "Запуск webhook-сервера на %s:%s%s", settings.host, settings.port, settings.webhook_path
    )
    await dp.handle_webhook(
        bot,
        host=settings.host,
        port=settings.port,
        path=settings.webhook_path,
        secret=settings.webhook_secret,
    )


async def run(settings: Settings, *, seed: bool = False) -> None:
    settings.validate()

    # БД №2: бизнес-данные. Работают только через repositories и services.
    database = Database(settings.db_path, schema_path=settings.schema_path)
    await database.init_schema()
    # БД №1: состояние чата.
    store = Store(settings.state_path)
    store.recover_deliveries()
    log.info("Очистка состояния чатов: %s", store.purge())
    bot = Bot(token=settings.token, auto_requests=False, auto_check_subscriptions=False)
    worker: asyncio.Task | None = None
    app: Application | None = None
    try:
        if seed:
            await seed_demo(database)
        services = await build_services(database, settings.admin_ids)

        app = Application(services, store, MaxTransport(bot))
        dp = build_dispatcher(app, bot)

        async def deliveries() -> None:
            next_purge = time.monotonic() + PURGE_INTERVAL
            while True:
                try:
                    await app.flush()
                    if time.monotonic() >= next_purge:
                        next_purge = time.monotonic() + PURGE_INTERVAL
                        log.info("Очистка состояния чатов: %s", store.purge())
                except Exception:
                    log.exception("Ошибка при отправке очереди сообщений")
                await asyncio.sleep(DELIVERY_INTERVAL)

        worker = asyncio.create_task(deliveries())
        if settings.mode == "webhook":
            await run_webhook(bot, dp, settings)
        else:
            await run_polling(bot, dp, settings)
    finally:
        if worker is not None:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
        if app is not None:
            await app.drain()
        await bot.close_session()
        store.close()
        await database.close()


async def run_until_signal(settings: Settings, *, seed: bool = False) -> None:
    """Запускает бота и корректно останавливает его по SIGINT/SIGTERM (docker stop)."""
    task = asyncio.create_task(run(settings, seed=seed))
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError):  # Windows
            loop.add_signal_handler(sig, task.cancel)
    try:
        await task
    except asyncio.CancelledError:
        log.info("Получен сигнал остановки")
