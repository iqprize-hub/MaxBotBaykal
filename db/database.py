import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool


class Database:
    """Подключение к SQLite и фабрика асинхронных сессий."""

    def __init__(
        self,
        db_path: str | None = None,
        schema_path: str | Path = "schema.sql",
    ) -> None:
        self.db_path = db_path or os.getenv("DB_PATH", "bot.db")
        self.schema_path = Path(schema_path)

        if self.db_path == ":memory:":
            url = "sqlite+aiosqlite:///:memory:"
            self.engine: AsyncEngine = create_async_engine(
                url,
                poolclass=StaticPool,
            )
        else:
            path = Path(self.db_path).expanduser().resolve()
            path.parent.mkdir(parents=True, exist_ok=True)
            url = f"sqlite+aiosqlite:///{path.as_posix()}"
            self.engine = create_async_engine(url)

        @event.listens_for(self.engine.sync_engine, "connect")
        def _enable_foreign_keys(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        self.session_factory = async_sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

    async def init_schema(self) -> None:
        """Применить schema.sql в одной транзакции."""
        script = self.schema_path.read_text(encoding="utf-8-sig")

        async with self.engine.begin() as connection:
            for statement in _split_sql_statements(script):
                # Управлением транзакцией занимается SQLAlchemy.
                normalized = statement.strip().rstrip(";").strip().upper()
                if normalized in {"BEGIN TRANSACTION", "COMMIT"}:
                    continue

                await connection.exec_driver_sql(statement)

    async def close(self) -> None:
        """Закрыть подключения к базе данных."""
        await self.engine.dispose()


def _split_sql_statements(script: str) -> Iterator[str]:
    """Разделить SQL-скрипт на операторы без разбиения внутри строк."""
    buffer = ""

    for line in script.splitlines(keepends=True):
        buffer += line

        if sqlite3.complete_statement(buffer):
            statement = buffer.strip()
            if statement:
                yield statement
            buffer = ""

    if buffer.strip():
        raise ValueError("schema.sql содержит незавершённый SQL-оператор")
