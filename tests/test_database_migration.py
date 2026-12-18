"""Миграция существующей БД: колонка parent_block_id добавляется без потери данных."""

import sqlite3
from pathlib import Path

import pytest

from db import Database
from dto import BlockCreateDTO
from repositories import SectionRepository

# Таблицы в том виде, в каком их создавала версия схемы до вложенных блоков.
OLD_SCHEMA = """
CREATE TABLE "regions" (
    "region_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "region_name" TEXT NOT NULL UNIQUE
);
CREATE TABLE "menu_sections" (
    "section_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "name" TEXT NOT NULL,
    "kind" TEXT NOT NULL
);
CREATE TABLE "info_header_blocks" (
    "block_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "header" TEXT NOT NULL,
    "section_id" INTEGER NOT NULL,
    "position" INTEGER NOT NULL DEFAULT 0,
    "region_id" INTEGER,
    FOREIGN KEY ("section_id") REFERENCES "menu_sections"("section_id") ON DELETE CASCADE,
    FOREIGN KEY ("region_id") REFERENCES "regions"("region_id") ON DELETE RESTRICT
);
CREATE TABLE "detailed_info_header" (
    "header_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "block_id" INTEGER NOT NULL UNIQUE,
    "answer" TEXT NOT NULL,
    "source_url" TEXT,
    FOREIGN KEY ("block_id") REFERENCES "info_header_blocks"("block_id") ON DELETE CASCADE
);
CREATE TABLE "block_photo" (
    "photo_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "block_id" INTEGER NOT NULL,
    "token" TEXT NOT NULL,
    "position" INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY ("block_id") REFERENCES "info_header_blocks"("block_id") ON DELETE CASCADE
);
INSERT INTO menu_sections (name, kind) VALUES ('О программе', 'content');
INSERT INTO info_header_blocks (header, section_id, position) VALUES ('О программе', 1, 0);
INSERT INTO info_header_blocks (header, section_id, position) VALUES ('Контакты', 1, 1);
INSERT INTO detailed_info_header (block_id, answer, source_url)
    VALUES (1, 'Старый текст', 'https://example.org');
INSERT INTO block_photo (block_id, token, position) VALUES (1, 'old-token', 0);
"""


@pytest.fixture
def old_db_path(tmp_path: Path) -> Path:
    path = tmp_path / "old.db"
    connection = sqlite3.connect(path)
    connection.executescript(OLD_SCHEMA)
    connection.close()
    return path


def _columns(path: Path, table: str = "info_header_blocks") -> set[str]:
    connection = sqlite3.connect(path)
    try:
        return {row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')}
    finally:
        connection.close()


@pytest.mark.asyncio
async def test_old_database_is_migrated_and_keeps_data(old_db_path: Path) -> None:
    assert "parent_block_id" not in _columns(old_db_path)
    assert "description" not in _columns(old_db_path, "menu_sections")

    database = Database(str(old_db_path), schema_path="schema.sql")
    try:
        await database.init_schema()
        # Повторный старт (init_schema вызывается при каждом запуске бота) ничего не ломает.
        await database.init_schema()

        repository = SectionRepository(database.session_factory)

        assert "parent_block_id" in _columns(old_db_path)
        assert "description" in _columns(old_db_path, "menu_sections")

        # Старые разделы остались без описания (показывается стандартная подпись).
        assert [item.description for item in await repository.get_main_menu()] == [None]

        # Старые данные на месте и остались «корневыми».
        root, total = await repository.blocks(1, limit=10, offset=0)
        assert total == 2
        assert [item.title for item in root] == ["О программе", "Контакты"]

        old_block = await repository.block_detail(1)
        assert old_block is not None
        assert old_block.body == "Старый текст"
        assert old_block.source_url == "https://example.org"
        assert old_block.photo_tokens == ["old-token"]
        assert old_block.parent_block_id is None

        # Вложенность работает на мигрированной БД, включая каскадное удаление.
        child_id = await repository.create_block(
            BlockCreateDTO(parent_block_id=1, title="Вложенный", body="Текст")
        )
        assert (await repository.block_detail(child_id)).section_id == 1  # type: ignore[union-attr]

        await repository.delete_block(1)
        assert await repository.block_detail(1) is None
        assert await repository.block_detail(child_id) is None
        assert await repository.block_detail(2, require_detail=False) is not None
    finally:
        await database.close()

    connection = sqlite3.connect(old_db_path)
    try:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        indexes = connection.execute('PRAGMA index_list("info_header_blocks")')
        index_names = {row[1] for row in indexes}
        assert "idx_blocks_parent" in index_names
    finally:
        connection.close()


@pytest.mark.asyncio
async def test_fresh_database_gets_column_from_schema(tmp_path: Path) -> None:
    path = tmp_path / "fresh.db"
    database = Database(str(path), schema_path="schema.sql")
    try:
        await database.init_schema()
        await database.init_schema()
    finally:
        await database.close()

    assert "parent_block_id" in _columns(path)
