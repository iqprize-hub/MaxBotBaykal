import argparse
import asyncio
import logging

from .config import ConfigError, Settings
from .runner import run_until_signal


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Бот MAX. Режим работы: polling или webhook.")
    parser.add_argument(
        "--mode",
        choices=["polling", "webhook"],
        help="Способ получения обновлений (по умолчанию BOT_MODE из окружения, иначе polling)",
    )
    parser.add_argument(
        "--drop-webhook",
        action="store_true",
        default=None,
        help="Для polling: удалить существующую подписку на webhook вместо отказа от запуска",
    )
    parser.add_argument(
        "--seed-demo",
        action="store_true",
        help="Заполнить пустые таблицы бизнес-БД демонстрационными данными",
    )
    return parser.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    try:
        settings = Settings.from_env().with_overrides(
            mode=args.mode, drop_webhook=args.drop_webhook
        )
        settings.validate()
    except ConfigError as exc:
        raise SystemExit(str(exc)) from exc
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    try:
        asyncio.run(run_until_signal(settings, seed=args.seed_demo))
    except ConfigError as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
