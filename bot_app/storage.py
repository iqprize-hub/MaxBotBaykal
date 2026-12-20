"""Хранилище состояния чата (БД №1).

Здесь живёт только то, что относится к самому боту, а не к бизнес-данным:
сессии диалогов, дедупликация входящих событий, блокировки идемпотентных
операций и очередь исходящих сообщений.

Бизнес-данные (меню, проекты, вопросы, справочники, админы) лежат во второй БД
и доступны только через пакеты services и repositories.

Хранилище не копит историю: отправленные сообщения удаляются из очереди сразу, а
служебные записи (события, блокировки, id сообщений экранов) чистятся по давности
в purge(). Размер файла зависит от активности за последние дни, а не от возраста бота.
"""

import json
import sqlite3
import time
import uuid
from pathlib import Path

# Сколько хранить служебные записи (секунды).
EVENTS_TTL = 7 * 86400  # дедупликация: MAX повторно присылает обновления только вскоре после сбоя
CLAIMS_TTL = 30 * 86400  # блокировки идемпотентных операций
STUCK_DELIVERIES_TTL = 7 * 86400  # зависшие и неудавшиеся отправки — только для разбора
SCREEN_MESSAGES_TTL = 2 * 86400  # id сообщений нужны, чтобы удалить экран при «← Назад»


class Store:
    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), timeout=20)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS sessions(user_id INTEGER PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, created REAL);
            CREATE TABLE IF NOT EXISTS claims(
                resource TEXT PRIMARY KEY, owner INTEGER NOT NULL, result TEXT, created REAL
            );
            CREATE TABLE IF NOT EXISTS deliveries(
                id TEXT PRIMARY KEY, target INTEGER NOT NULL, body TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending', updated REAL NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, available REAL NOT NULL DEFAULT 0
            );
            -- Сообщения, из которых состоит экран (альбом + текст), чтобы удалить их целиком.
            CREATE TABLE IF NOT EXISTS screen_messages(
                mid TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
                screen TEXT NOT NULL, created REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_screen_messages_screen
                ON screen_messages(user_id, screen);
        """)
        self._migrate()
        self.db.commit()

    def _migrate(self):
        """Довести БД состояния, созданную старой версией, до актуальной схемы."""
        now = time.time()
        for table in ("events", "claims"):
            # Имя таблицы берётся из фиксированного кортежа выше, не из пользовательского ввода.
            columns = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}
            if "created" not in columns:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN created REAL")
            # Старые записи считаются созданными «сейчас»: срок хранения идёт с первого запуска.
            self.db.execute(
                f"UPDATE {table} SET created=? WHERE created IS NULL",  # noqa: S608
                (now,),
            )
        # Очередь опрашивается каждые 2 секунды: без индекса это полный просмотр таблицы.
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_deliveries_status ON deliveries(status, available)"
        )

    def close(self):
        self.db.close()

    @staticmethod
    def next_id():
        return uuid.uuid4().hex

    # --- сессии диалогов ---------------------------------------------------
    def session(self, user_id):
        row = self.db.execute("SELECT body FROM sessions WHERE user_id=?", (user_id,)).fetchone()
        return json.loads(row["body"]) if row else {"phase": "", "data": {}, "nonce": ""}

    def set_session(self, user_id, phase="", data=None):
        session = {"phase": phase, "data": data or {}, "nonce": self.next_id()[:16]}
        with self.db:
            self.db.execute(
                "INSERT INTO sessions VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET body=excluded.body",  # noqa: E501
                (user_id, json.dumps(session, ensure_ascii=False)),
            )
        return session

    # --- идемпотентность ---------------------------------------------------
    def begin_event(self, event_id):
        with self.db:
            return bool(
                self.db.execute(
                    "INSERT OR IGNORE INTO events(id,created) VALUES(?,?)", (event_id, time.time())
                ).rowcount
            )

    def claim(self, resource, owner):
        with self.db:
            return bool(
                self.db.execute(
                    "INSERT OR IGNORE INTO claims(resource,owner,created) VALUES(?,?,?)",
                    (resource, owner, time.time()),
                ).rowcount
            )

    def finish_claim(self, resource, result):
        with self.db:
            self.db.execute("UPDATE claims SET result=? WHERE resource=?", (str(result), resource))

    def claim_result(self, resource):
        row = self.db.execute("SELECT result FROM claims WHERE resource=?", (resource,)).fetchone()
        return row["result"] if row else None

    def release_claim(self, resource):
        """Снимает незавершённую блокировку, чтобы операцию можно было повторить."""
        with self.db:
            self.db.execute("DELETE FROM claims WHERE resource=? AND result IS NULL", (resource,))

    # --- очередь исходящих сообщений ----------------------------------------
    def enqueue(self, key, target, body):
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO deliveries(id,target,body,updated) VALUES(?,?,?,?)",
                (key, target, json.dumps(body, ensure_ascii=False), time.time()),
            )

    def pending(self):
        return self.db.execute(
            "SELECT * FROM deliveries WHERE status='pending' AND available<=? ORDER BY rowid LIMIT 50",  # noqa: E501
            (time.time(),),
        ).fetchall()

    def take_delivery(self, key):
        with self.db:
            return bool(
                self.db.execute(
                    "UPDATE deliveries SET status='sending',updated=?,attempts=attempts+1 "
                    "WHERE id=? AND status='pending'",
                    (time.time(), key),
                ).rowcount
            )

    # Эти статусы окончательные и ничего не гарантируют: строка очереди больше не нужна.
    _FINAL_STATUSES = ("sent", "cancelled")

    def delivery_status(self, key, status, delay=0):
        with self.db:
            if status in self._FINAL_STATUSES:
                self.db.execute("DELETE FROM deliveries WHERE id=?", (key,))
                return
            self.db.execute(
                "UPDATE deliveries SET status=?,updated=?,available=? WHERE id=?",
                (status, time.time(), time.time() + delay, key),
            )

    def recover_deliveries(self):
        # Сервер мог принять сообщение до остановки процесса — повторно не отправляем.
        with self.db:
            self.db.execute("UPDATE deliveries SET status='uncertain' WHERE status='sending'")

    def delivery_counts(self):
        return {
            r["status"]: r["n"]
            for r in self.db.execute("SELECT status,COUNT(*) AS n FROM deliveries GROUP BY status")
        }

    # --- очистка ------------------------------------------------------------
    def purge(self, now=None):
        """Удаляет устаревшие служебные записи. Возвращает, сколько строк удалено по таблицам."""
        now = time.time() if now is None else now
        with self.db:
            return {
                # «sent»/«cancelled» остались от старых версий, которые хранили всю историю.
                "deliveries": self.db.execute(
                    "DELETE FROM deliveries WHERE status IN ('sent','cancelled') "
                    "OR (status IN ('failed','uncertain') AND updated<?)",
                    (now - STUCK_DELIVERIES_TTL,),
                ).rowcount,
                "events": self.db.execute(
                    "DELETE FROM events WHERE created<?", (now - EVENTS_TTL,)
                ).rowcount,
                "claims": self.db.execute(
                    "DELETE FROM claims WHERE created<?", (now - CLAIMS_TTL,)
                ).rowcount,
                "screen_messages": self.db.execute(
                    "DELETE FROM screen_messages WHERE created<?", (now - SCREEN_MESSAGES_TTL,)
                ).rowcount,
            }

    # --- экраны: id сообщений, отправленных в ответ на одно событие ----------
    def add_screen_messages(self, user_id, screen, mids):
        with self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO screen_messages(mid,user_id,screen,created) "
                "VALUES(?,?,?,?)",
                [(mid, user_id, screen, time.time()) for mid in mids],
            )

    def screen_messages(self, user_id, mid):
        """Все сообщения экрана, к которому относится mid (включая сам mid)."""
        rows = self.db.execute(
            "SELECT mid FROM screen_messages WHERE user_id=? AND screen="
            "(SELECT screen FROM screen_messages WHERE mid=? AND user_id=?) ORDER BY rowid",
            (user_id, mid, user_id),
        ).fetchall()
        return [r["mid"] for r in rows]

    def forget_messages(self, mids):
        with self.db:
            self.db.executemany("DELETE FROM screen_messages WHERE mid=?", [(m,) for m in mids])
