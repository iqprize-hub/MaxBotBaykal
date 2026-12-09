import json
import sqlite3
import time
import uuid
from pathlib import Path


class Store:
    """Small durable bot-owned store, separate from the team's business DB."""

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
            CREATE TABLE IF NOT EXISTS overrides(
                kind TEXT NOT NULL, id INTEGER NOT NULL, revision INTEGER NOT NULL,
                body TEXT NOT NULL, PRIMARY KEY(kind,id)
            );
            CREATE TABLE IF NOT EXISTS deliveries(
                id TEXT PRIMARY KEY, target INTEGER NOT NULL, body TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending', updated REAL NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, available REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS reference_entities(
                kind TEXT NOT NULL, id INTEGER NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY(kind,id)
            );
        """)
        self.db.commit()

    def close(self):
        self.db.close()

    @staticmethod
    def next_id():
        return uuid.uuid4().hex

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
        with self.db:
            self.db.execute("DELETE FROM claims WHERE resource=? AND result IS NULL", (resource,))

    def override(self, kind, item_id):
        row = self.db.execute(
            "SELECT body FROM overrides WHERE kind=? AND id=?", (kind, item_id)
        ).fetchone()
        return json.loads(row["body"]) if row else {}

    def revision(self, kind, item_id):
        row = self.db.execute(
            "SELECT revision FROM overrides WHERE kind=? AND id=?", (kind, item_id)
        ).fetchone()
        return row["revision"] if row else 0

    def save_override(self, kind, item_id, changes, expected_revision):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO overrides VALUES(?,?,0,'{}')", (kind, item_id))
            current = self.override(kind, item_id)
            current.update(changes)
            changed = self.db.execute(
                "UPDATE overrides SET revision=revision+1,body=? WHERE kind=? AND id=? AND revision=?",  # noqa: E501
                (json.dumps(current, ensure_ascii=False), kind, item_id, expected_revision),
            )
            return bool(changed.rowcount)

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
        # The API may have accepted a message before a process stopped.
        with self.db:
            self.db.execute("UPDATE deliveries SET status='uncertain' WHERE status='sending'")

    def delivery_counts(self):
        return {
            r["status"]: r["n"]
            for r in self.db.execute("SELECT status,COUNT(*) AS n FROM deliveries GROUP BY status")
        }

    def entities(self, kind):
        return [
            json.loads(row["body"])
            for row in self.db.execute(
                "SELECT body FROM reference_entities WHERE kind=? ORDER BY id", (kind,)
            )
        ]

    def entity(self, kind, item_id):
        row = self.db.execute(
            "SELECT body FROM reference_entities WHERE kind=? AND id=?", (kind, item_id)
        ).fetchone()
        return json.loads(row["body"]) if row else None

    def put_entity(self, kind, data, item_id=None):
        with self.db:
            if item_id is None:
                item_id = self.db.execute(
                    "SELECT COALESCE(MAX(id),0)+1 FROM reference_entities WHERE kind=?", (kind,)
                ).fetchone()[0]
            data = {**data, "id": item_id}
            self.db.execute(
                "INSERT INTO reference_entities VALUES(?,?,?) "
                "ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body",
                (kind, item_id, json.dumps(data, ensure_ascii=False)),
            )
        return item_id
