PRAGMA foreign_keys = ON;

BEGIN TRANSACTION;

-- Справочники
CREATE TABLE IF NOT EXISTS "regions" (
    "region_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "region_name" TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS "legal_forms" (
    "form_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "form_name" TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS "types_of_activity" (
    "type_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "type_name" TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS "project_stages" (
    "stage_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "stage_name" TEXT NOT NULL UNIQUE
);

-- Администраторы 
CREATE TABLE IF NOT EXISTS "admin_info" (
    "user_id" INTEGER PRIMARY KEY NOT NULL,
    "added_at" TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Разделы меню
CREATE TABLE IF NOT EXISTS "menu_sections" (
    "section_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "name" TEXT NOT NULL,
    "kind" TEXT NOT NULL,
    "description" TEXT
);

-- Информационные блоки внутри разделов.
-- Блоки образуют дерево: parent_block_id = NULL означает «блок лежит прямо в разделе
-- меню», иначе блок вложен в другой блок. section_id у вложенного блока всегда равен
-- section_id его родителя (корневого раздела меню), это упрощает навигацию «назад».
-- Удаление родителя каскадно удаляет всех потомков (а вместе с ними текст и фото).
CREATE TABLE IF NOT EXISTS "info_header_blocks" (
    "block_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "header" TEXT NOT NULL,
    "section_id" INTEGER NOT NULL,
    "parent_block_id" INTEGER,
    "position" INTEGER NOT NULL DEFAULT 0,
    "region_id" INTEGER,
    FOREIGN KEY ("section_id") REFERENCES "menu_sections"("section_id") ON DELETE CASCADE,
    FOREIGN KEY ("parent_block_id") REFERENCES "info_header_blocks"("block_id") ON DELETE CASCADE,
    FOREIGN KEY ("region_id") REFERENCES "regions"("region_id") ON DELETE RESTRICT
);

-- Список вложенных блоков и каскадное удаление ищут потомков по родителю.
CREATE INDEX IF NOT EXISTS "idx_blocks_parent"
    ON "info_header_blocks" ("parent_block_id", "position");

-- Подробная информация 
CREATE TABLE IF NOT EXISTS "detailed_info_header" (
    "header_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "block_id" INTEGER NOT NULL UNIQUE,
    "answer" TEXT NOT NULL,
    "source_url" TEXT,
    FOREIGN KEY ("block_id") REFERENCES "info_header_blocks"("block_id") ON DELETE CASCADE
);

-- Фотографии информационных блоков (хранятся только токены MAX, файлов нет)
CREATE TABLE IF NOT EXISTS "block_photo" (
    "photo_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "block_id" INTEGER NOT NULL,
    "token" TEXT NOT NULL,
    "position" INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY ("block_id") REFERENCES "info_header_blocks"("block_id") ON DELETE CASCADE
);

-- Проекты пользователей и их модерация
CREATE TABLE IF NOT EXISTS "projects" (
    "project_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "author_id" INTEGER NOT NULL,
    "project_name" TEXT NOT NULL,
    "description" TEXT NOT NULL,
    "project_link" TEXT,
    "region_id" INTEGER NOT NULL,
    "form_id" INTEGER NOT NULL,
    "stage_id" INTEGER NOT NULL,
    "activity_kind_id" INTEGER NOT NULL,
    "status" TEXT NOT NULL DEFAULT 'pending' CHECK ("status" IN ('pending', 'approved', 'rejected')),
    "created_at" TEXT NOT NULL DEFAULT (datetime('now')),
    "reviewed_at" TEXT,
    "reviewed_by" INTEGER,
    FOREIGN KEY ("region_id") REFERENCES "regions"("region_id") ON DELETE RESTRICT,
    FOREIGN KEY ("form_id") REFERENCES "legal_forms"("form_id") ON DELETE RESTRICT,
    FOREIGN KEY ("stage_id") REFERENCES "project_stages"("stage_id") ON DELETE RESTRICT,
    FOREIGN KEY ("activity_kind_id") REFERENCES "types_of_activity"("type_id") ON DELETE RESTRICT
);

-- Фотографии проектов 
CREATE TABLE IF NOT EXISTS "project_photo" (
    "photo_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "project_id" INTEGER NOT NULL,
    "token" TEXT NOT NULL,
    "position" INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY ("project_id") REFERENCES "projects"("project_id") ON DELETE CASCADE
);

-- Обращения пользователей с вопросами к администраторам
CREATE TABLE IF NOT EXISTS "user_questions" (
    "question_id" INTEGER PRIMARY KEY AUTOINCREMENT,
    "user_id" INTEGER NOT NULL,
    "topic" TEXT NOT NULL,
    "text" TEXT NOT NULL,
    "phone" TEXT,
    "email" TEXT,
    "is_answered" INTEGER NOT NULL DEFAULT 0 CHECK ("is_answered" IN (0, 1)),
    "answer" TEXT,
    "answered_by" INTEGER,
    "created_at" TEXT NOT NULL DEFAULT (datetime('now')),
    "answered_at" TEXT
);

COMMIT;