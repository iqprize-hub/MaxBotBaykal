"""Настройки бота из переменных окружения."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit

MODES = ("polling", "webhook")
DEFAULT_WEBHOOK_PATH = "/max/webhook"
MIN_SECRET_LENGTH = 24
_ROOT = Path(__file__).resolve().parent.parent


class ConfigError(Exception):
    """Некорректные или отсутствующие настройки."""


@dataclass(frozen=True)
class Settings:
    token: str
    mode: str = "polling"
    # БД №1 — состояние чата (сессии, очередь сообщений, дедупликация).
    state_path: str = "data/bot-state.sqlite3"
    # БД №2 — бизнес-данные, с которыми работают services/repositories.
    db_path: str = "data/bot.db"
    schema_path: Path = _ROOT / "schema.sql"
    # Администраторы, которых нужно гарантированно добавить в БД при старте.
    admin_ids: frozenset[int] = frozenset()
    # Webhook: публичный URL (для автоматической подписки), секрет и параметры сервера.
    webhook_url: str = ""
    webhook_secret: str = ""
    host: str = "0.0.0.0"  # noqa: S104 - слушаем внутри контейнера
    port: int = 8080
    webhook_path: str = DEFAULT_WEBHOOK_PATH
    # Polling: удалить существующую подписку на webhook вместо отказа от запуска.
    drop_webhook: bool = False
    log_level: str = "INFO"

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if environ is None else environ

        def get(name: str, default: str = "") -> str:
            return env.get(name, default).strip()

        try:
            admin_ids = frozenset(int(x) for x in get("ADMIN_IDS").split(",") if x.strip())
            port = int(get("PORT", "8080"))
        except ValueError as exc:
            raise ConfigError("ADMIN_IDS и PORT должны содержать только числа") from exc

        webhook_url = get("WEBHOOK_URL")
        # Путь, на котором слушает сервер, должен совпадать с путём в публичном URL.
        path = get("WEBHOOK_PATH") or urlsplit(webhook_url).path or DEFAULT_WEBHOOK_PATH

        return cls(
            token=get("MAX_BOT_TOKEN"),
            mode=get("BOT_MODE", "polling").lower(),
            state_path=get("BOT_STATE_PATH", cls.state_path),
            db_path=get("DB_PATH", cls.db_path),
            schema_path=Path(get("SCHEMA_PATH") or cls.schema_path),
            admin_ids=admin_ids,
            webhook_url=webhook_url,
            webhook_secret=env.get("MAX_WEBHOOK_SECRET", ""),
            host=get("HOST", cls.host),
            port=port,
            webhook_path=path,
            drop_webhook=get("DROP_WEBHOOK").lower() in {"1", "true", "yes"},
            log_level=get("LOG_LEVEL", cls.log_level).upper(),
        )

    def with_overrides(self, **changes) -> "Settings":
        """Копия настроек; значения None (не переданные флаги CLI) пропускаются."""
        return replace(self, **{k: v for k, v in changes.items() if v is not None})

    def validate(self) -> None:
        if not self.token:
            raise ConfigError("Переменная окружения MAX_BOT_TOKEN не задана.")
        if self.mode not in MODES:
            raise ConfigError(f"Неизвестный режим «{self.mode}». Допустимо: {', '.join(MODES)}.")
        if self.mode == "webhook":
            if len(self.webhook_secret) < MIN_SECRET_LENGTH:
                raise ConfigError(
                    f"MAX_WEBHOOK_SECRET должен содержать не менее {MIN_SECRET_LENGTH} символов."
                )
            if self.webhook_url and not self.webhook_url.startswith("https://"):
                raise ConfigError("WEBHOOK_URL должен начинаться с https://")
