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
    """Подключение к SQLite и фабрика асинхронных сессий.

    Создаёт асинхронный движок SQLAlchemy, включает
    поддержку внешних ключей и предоставляет методы для инициализации
    схемы БД и корректного закрытия соединений.

    Attributes:
        db_path: Путь к файлу базы данных или ``":memory:"`` для БД в памяти.
        schema_path: Путь к SQL-файлу со схемой базы данных.
        engine: Асинхронный движок SQLAlchemy.
        session_factory: Фабрика асинхронных сессий для работы с БД.
    """

    def __init__(
        self,
        db_path: str | None = None,
        schema_path: str | Path = "schema.sql",
    ) -> None:
        """Создать движок БД и фабрику сессий.

        Args:
            db_path: Путь к файлу базы данных. Если не указан, берётся из
                переменной окружения ``DB_PATH``, а при её отсутствии
                используется ``"bot.db"``. Значение ``":memory:"`` создаёт
                БД в оперативной памяти.
            schema_path: Путь к SQL-файлу со схемой базы данных.
                По умолчанию ``"schema.sql"``.
        """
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
            """Включить внешние ключи для нового соединения.
            В SQLite проверка внешних ключей по умолчанию отключена и
            включается отдельно для каждого соединения.

            Args:
                dbapi_connection: Низкоуровневое DBAPI-соединение с SQLite.
                _connection_record: Служебная запись пула соединений
                    SQLAlchemy (не используется).
            """
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        self.session_factory = async_sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

    async def init_schema(self) -> None:
        """Применить schema.sql в одной транзакции.

        Читает файл схемы, разбивает его на отдельные SQL-операторы и
        выполняет их последовательно. Если любой оператор завершится
        ошибкой, вся транзакция откатывается.

        Raises:
            FileNotFoundError: Если файл схемы не найден.
            ValueError: Если в файле схемы есть незавершённый SQL-оператор.
        """
        script = self.schema_path.read_text(encoding="utf-8-sig")

        async with self.engine.begin() as connection:
            for statement in _split_sql_statements(script):
                normalized = statement.strip().rstrip(";").strip().upper()
                if normalized in {"BEGIN TRANSACTION", "COMMIT"}:
                    continue

                await connection.exec_driver_sql(statement)

    async def close(self) -> None:
        """Закрыть подключения к базе данных.
        Освобождает все соединения пула. 
        """
        await self.engine.dispose()


def _split_sql_statements(script: str) -> Iterator[str]:
    """Разделить SQL-скрипт на отдельные операторы.

    Разбиение выполняется не по символу ``;``, а с помощью
    ``sqlite3.complete_statement``, поэтому точки с запятой внутри строковых
    литералов, комментариев и тел триггеров не считаются концом оператора.

    Args:
        script: Полный текст SQL-скрипта.

    Yields:
        Очередной SQL-оператор без ведущих и замыкающих пробелов.

    Raises:
        ValueError: Если в конце скрипта остался незавершённый оператор.
    """
    buffer = ""

    for line in script.splitlines(keepends=True):
        buffer += line

        # Накапливаем строки, пока SQLite не сообщит, что в буфере
        # лежит один или несколько завершённых операторов.
        if sqlite3.complete_statement(buffer):
            statement = buffer.strip()
            if statement:
                yield statement
            buffer = ""

    if buffer.strip():
        raise ValueError("schema.sql содержит незавершённый SQL-оператор")