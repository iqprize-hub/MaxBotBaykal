"""Хранилище состояния чата (БД №1).

Здесь живёт только то, что относится к самому боту, а не к бизнес-данным:
сессии диалогов, дедупликация входящих событий, блокировки идемпотентных
операций и очередь исходящих сообщений.

Бизнес-данные (меню, проекты, вопросы, справочники, админы) лежат во второй БД
и доступны только через пакеты services и repositories.
"""

import json
import sqlite3
import time
import uuid
from pathlib import Path


class Store:
    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), timeout=20)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS sessions(user_id INTEGER PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS claims(
                resource TEXT PRIMARY KEY, owner INTEGER NOT NULL, result TEXT
            );
            CREATE TABLE IF NOT EXISTS deliveries(
                id TEXT PRIMARY KEY, target INTEGER NOT NULL, body TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending', updated REAL NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, available REAL NOT NULL DEFAULT 0
            );
        """)
        self.db.commit()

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
                self.db.execute("INSERT OR IGNORE INTO events VALUES(?)", (event_id,)).rowcount
            )

    def claim(self, resource, owner):
        with self.db:
            return bool(
                self.db.execute(
                    "INSERT OR IGNORE INTO claims(resource,owner) VALUES(?,?)", (resource, owner)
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

    def delivery_status(self, key, status, delay=0):
        with self.db:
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
