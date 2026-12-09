import argparse
import asyncio
import importlib
import inspect
import logging
import os
from contextlib import suppress

from maxapi import Bot

from .application import Application
from .max_transport import MaxTransport, build_dispatcher
from .reference import reference_services
from .storage import Store


async def main():
    parser = argparse.ArgumentParser(
        description="MAX project bot. No webhook registration is performed."
    )
    parser.add_argument(
        "--demo", action="store_true", help="Explicitly use test content and reference repositories"
    )
    parser.add_argument(
        "--polling", action="store_true", help="Development only; refuses an existing webhook"
    )
    parser.add_argument(
        "--check", action="store_true", help="Offline smoke check, no token or network"
    )
    args = parser.parse_args()
    if args.check:
        from .domain import Incoming

        class Offline:
            async def send(self, target, body):
                if not body["text"] or target != 1:
                    raise RuntimeError("Offline transport check failed")

        store = Store(":memory:")
        app = Application(reference_services(store, {100}), store, Offline())
        await app.handle(Incoming(1, "check", text="/start"))
        if store.delivery_counts() != {"sent": 1}:
            raise RuntimeError("Offline delivery check failed")
        store.close()
        print("Offline check OK. MAX API was not called.")
        return
    token = os.environ.get("MAX_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit(
            "Set MAX_BOT_TOKEN in the process environment. Use --check for an offline check."
        )
    secret = os.environ.get("MAX_WEBHOOK_SECRET", "")
    if not args.polling and len(secret) < 24:
        raise SystemExit("MAX_WEBHOOK_SECRET must contain at least 24 characters.")
    store = Store(os.environ.get("BOT_STATE_PATH", "data/bot-state.sqlite3"))
    store.recover_deliveries()
    if args.demo:
        admins = {
            int(x.strip()) for x in os.environ.get("DEMO_ADMIN_IDS", "").split(",") if x.strip()
        }
        if not admins:
            raise SystemExit("Set DEMO_ADMIN_IDS for reference mode.")
        services = reference_services(store, admins)
    else:
        factory = os.environ.get("BOT_SERVICE_FACTORY", "")
        if ":" not in factory:
            raise SystemExit(
                "Set BOT_SERVICE_FACTORY=module:factory for the completed team services, or explicitly use --demo."  # noqa: E501
            )
        module, name = factory.rsplit(":", 1)
        services = getattr(importlib.import_module(module), name)()
        if inspect.isawaitable(services):
            services = await services
    bot = Bot(token=token, auto_requests=False, auto_check_subscriptions=False)
    app = Application(services, store, MaxTransport(bot))
    dp = build_dispatcher(app, bot)

    async def deliveries():
        while True:
            await app.flush()
            await asyncio.sleep(2)

    worker = asyncio.create_task(deliveries())
    try:
        if args.polling:
            subscriptions = await bot.get_subscriptions()
            if subscriptions and subscriptions.subscriptions:
                raise SystemExit(
                    "This bot already has a webhook. Nothing was changed. Stop and check its deployment."  # noqa: E501
                )
            await dp.start_polling(bot)
        else:
            await dp.handle_webhook(
                bot,
                host=os.environ.get("HOST", "0.0.0.0"),  # noqa: S104 - container listener
                port=int(os.environ.get("PORT", "8080")),
                path="/max/webhook",
                secret=secret,
            )
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker
        await bot.close_session()
        store.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(main())
