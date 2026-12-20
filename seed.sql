-- Начальные данные для бизнес-БД (после применения schema.sql).
-- Скрипт идемпотентный: повторный запуск дубликатов не создаёт.
-- Запуск: sqlite3 data/bot.db < seed.sql

PRAGMA foreign_keys = ON;
BEGIN TRANSACTION;

-- ---------------------------------------------------------------
-- Администраторы. Замените id на реальные id пользователей MAX.
-- ---------------------------------------------------------------
INSERT OR IGNORE INTO admin_info (user_id) VALUES (448878324);

-- ---------------------------------------------------------------
-- Кнопки главного меню (порядок = порядок section_id).
-- kind: content | best_practices | my_region | ask_question
-- ---------------------------------------------------------------
INSERT INTO menu_sections (name, kind)
SELECT 'О программе Ай! Байкальская деревня', 'content'
WHERE NOT EXISTS (SELECT 1 FROM menu_sections WHERE kind = 'content' AND name = 'О проекте');

INSERT INTO menu_sections (name, kind)
SELECT 'Лучшие практики', 'best_practices'
WHERE NOT EXISTS (SELECT 1 FROM menu_sections WHERE kind = 'best_practices');

INSERT INTO menu_sections (name, kind)
SELECT 'Возможности в моём регионе', 'my_region'
WHERE NOT EXISTS (SELECT 1 FROM menu_sections WHERE kind = 'my_region');

INSERT INTO menu_sections (name, kind)
SELECT 'Задать вопрос', 'ask_question'
WHERE NOT EXISTS (SELECT 1 FROM menu_sections WHERE kind = 'ask_question');

-- ---------------------------------------------------------------
-- Справочники для анкеты проекта (name уникален — дубли игнорируются)
-- ---------------------------------------------------------------
INSERT OR IGNORE INTO regions (region_name) VALUES
    ('Забайкальский край'),
    ('Республика Бурятия'),
    ('Иркутская область'),
    ('Красноярский край');

INSERT OR IGNORE INTO legal_forms (form_name) VALUES
    ('НКО'),
    ('Инициативная группа'),
    ('Индивидуальный предприниматель'),
    ('Физическое лицо');

INSERT OR IGNORE INTO types_of_activity (type_name) VALUES
    ('Экология'),
    ('Образование'),
    ('Культура'),
    ('Социальная поддержка'),
    ('Спорт и здоровье');

INSERT OR IGNORE INTO project_stages (stage_name) VALUES
    ('Идея'),
    ('Реализуется'),
    ('Завершён');

-- ---------------------------------------------------------------
-- Блоки раздела «О проекте» (кнопки внутри раздела + подробный текст)
-- ---------------------------------------------------------------
INSERT INTO info_header_blocks (header, section_id, position)
SELECT 'Что здесь можно сделать', s.section_id, 0
FROM menu_sections s
WHERE s.kind = 'content' AND s.name = 'О проекте'
  AND NOT EXISTS (
      SELECT 1 FROM info_header_blocks b
      WHERE b.section_id = s.section_id AND b.header = 'Что здесь можно сделать'
  );

INSERT INTO detailed_info_header (block_id, answer, source_url)
SELECT b.block_id,
       'Здесь собраны материалы о региональных проектах: можно посмотреть одобренные практики, предложить свою или задать вопрос команде.',
       NULL
FROM info_header_blocks b
WHERE b.header = 'Что здесь можно сделать'
  AND NOT EXISTS (SELECT 1 FROM detailed_info_header d WHERE d.block_id = b.block_id);

INSERT INTO info_header_blocks (header, section_id, position)
SELECT 'Как предложить проект', s.section_id, 1
FROM menu_sections s
WHERE s.kind = 'content' AND s.name = 'О проекте'
  AND NOT EXISTS (
      SELECT 1 FROM info_header_blocks b
      WHERE b.section_id = s.section_id AND b.header = 'Как предложить проект'
  );

INSERT INTO detailed_info_header (block_id, answer, source_url)
SELECT b.block_id,
       'Откройте «Лучшие практики» → «Предложить проект», заполните анкету и отправьте её. После проверки администратором проект появится в списке одобренных.',
       NULL
FROM info_header_blocks b
WHERE b.header = 'Как предложить проект'
  AND NOT EXISTS (SELECT 1 FROM detailed_info_header d WHERE d.block_id = b.block_id);

-- ---------------------------------------------------------------
-- Блок раздела «Возможности в моём регионе».
-- region_id задан => блок виден только выбравшим этот регион.
-- ---------------------------------------------------------------
INSERT INTO info_header_blocks (header, section_id, position, region_id)
SELECT 'Гранты и конкурсы региона', s.section_id, 0, r.region_id
FROM menu_sections s, regions r
WHERE s.kind = 'my_region' AND r.region_name = 'Забайкальский край'
  AND NOT EXISTS (
      SELECT 1 FROM info_header_blocks b
      WHERE b.section_id = s.section_id AND b.header = 'Гранты и конкурсы региона'
        AND b.region_id = r.region_id
  );

INSERT INTO detailed_info_header (block_id, answer, source_url)
SELECT b.block_id,
       'Здесь будет актуальный список региональных грантов и конкурсов. Замените этот текст на реальный.',
       'https://example.org/grants'
FROM info_header_blocks b
WHERE b.header = 'Гранты и конкурсы региона'
  AND NOT EXISTS (SELECT 1 FROM detailed_info_header d WHERE d.block_id = b.block_id);

-- ---------------------------------------------------------------
-- Фото блока: хранятся только токены MAX (строки), сами файлы нигде не лежат.
-- Токен можно взять из вложения-фото, которое админ присылает боту.
-- Раскомментируйте и подставьте реальные токены (position задаёт порядок).
-- ---------------------------------------------------------------
-- INSERT INTO block_photo (block_id, token, position)
-- SELECT block_id, 'ТОКЕН_ФОТО_1', 0 FROM info_header_blocks WHERE header = 'Что здесь можно сделать';
-- INSERT INTO block_photo (block_id, token, position)
-- SELECT block_id, 'ТОКЕН_ФОТО_2', 1 FROM info_header_blocks WHERE header = 'Что здесь можно сделать';

COMMIT;
