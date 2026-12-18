"""Хранилище состояния чатов не копит историю: очередь, события и блокировки чистятся."""

import sqlite3
import time
from pathlib import Path

from bot_app.storage import (
    CLAIMS_TTL,
    EVENTS_TTL,
    SCREEN_MESSAGES_TTL,
    STUCK_DELIVERIES_TTL,
    Store,
)


def rows(store: Store, table: str) -> int:
    return store.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608


def test_sent_and_cancelled_deliveries_leave_the_queue_immediately() -> None:
    store = Store(":memory:")
    for key in ("a", "b", "c"):
        store.enqueue(key, 1, {"text": key})
    for key in ("a", "b"):
        assert store.take_delivery(key)
    store.delivery_status("a", "sent")
    store.delivery_status("b", "failed")
    store.delivery_status("c", "cancelled")

    # В очереди остаётся только то, что нужно для разбора: неудавшаяся отправка.
    assert store.delivery_counts() == {"failed": 1}
    assert store.pending() == []


def test_purge_removes_only_expired_records() -> None:
    store = Store(":memory:")
    now = time.time()
    store.begin_event("fresh-event")
    store.claim("fresh-claim", 1)
    store.enqueue("stuck", 1, {"text": "x"})
    store.take_delivery("stuck")
    store.delivery_status("stuck", "uncertain")
    store.add_screen_messages(1, "s1", ["m1"])

    # Сразу после создания ничего не удаляется (включая «зависшие» отправки).
    assert store.purge(now=now + 60) == {
        "deliveries": 0, "events": 0, "claims": 0, "screen_messages": 0,
    }

    # Каждая запись живёт своё время.
    assert store.purge(now=now + SCREEN_MESSAGES_TTL + 60)["screen_messages"] == 1
    assert rows(store, "events") == 1
    assert EVENTS_TTL == STUCK_DELIVERIES_TTL   # у событий и зависших отправок общий срок
    expired = store.purge(now=now + EVENTS_TTL + 60)
    assert (expired["events"], expired["deliveries"]) == (1, 1)
    assert rows(store, "claims") == 1
    assert store.purge(now=now + CLAIMS_TTL + 60)["claims"] == 1


def test_purge_keeps_sessions_and_unsent_messages() -> None:
    store = Store(":memory:")
    store.set_session(1, "a:edit", {"x": 1})
    store.enqueue("pending-one", 1, {"text": "ждёт отправки"})

    store.purge(now=time.time() + 365 * 86400)

    assert store.session(1)["phase"] == "a:edit"
    assert store.delivery_counts() == {"pending": 1}


def test_purge_drops_legacy_sent_history() -> None:
    # Файл, созданный старой версией, хранил все отправленные сообщения со статусом «sent».
    store = Store(":memory:")
    for key in ("a", "b"):
        store.db.execute(
            "INSERT INTO deliveries(id,target,body,status,updated) VALUES(?,1,'{}','sent',?)",
            (key, time.time()),
        )

    assert store.purge()["deliveries"] == 2
    assert rows(store, "deliveries") == 0


def test_old_state_file_is_migrated_without_losing_data(tmp_path: Path) -> None:
    path = tmp_path / "old-state.sqlite3"
    old = sqlite3.connect(path)
    old.executescript(
        """
        CREATE TABLE events(id TEXT PRIMARY KEY);
        CREATE TABLE claims(resource TEXT PRIMARY KEY, owner INTEGER NOT NULL, result TEXT);
        CREATE TABLE deliveries(
            id TEXT PRIMARY KEY, target INTEGER NOT NULL, body TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending', updated REAL NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0, available REAL NOT NULL DEFAULT 0
        );
        INSERT INTO events VALUES('callback:1');
        INSERT INTO claims VALUES('delblock:7', 1, 'deleted');
        INSERT INTO deliveries(id,target,body,status,updated) VALUES('d1',1,'{}','sent',1.0);
        INSERT INTO deliveries(id,target,body,status,updated) VALUES('d2',1,'{}','pending',1.0);
        """
    )
    old.commit()
    old.close()

    for _ in range(2):  # повторное открытие не ломает уже мигрированную БД
        store = Store(str(path))
        assert not store.begin_event("callback:1")  # старое событие по-прежнему «уже было»
        assert store.claim_result("delblock:7") == "deleted"

    created = store.db.execute("SELECT created FROM events").fetchone()[0]
    assert created is not None and abs(created - time.time()) < 60
    indexes = {r[1] for r in store.db.execute("PRAGMA index_list(deliveries)")}
    assert "idx_deliveries_status" in indexes

    store.purge()
    assert store.delivery_counts() == {"pending": 1}   # история ушла, очередь цела


def test_screen_messages_are_grouped_per_user_and_screen() -> None:
    store = Store(":memory:")
    store.add_screen_messages(1, "e1", ["a1", "a2"])
    store.add_screen_messages(1, "e2", ["b1"])
    store.add_screen_messages(2, "e1", ["c1"])   # тот же экран у другого пользователя

    assert store.screen_messages(1, "a2") == ["a1", "a2"]
    assert store.screen_messages(1, "b1") == ["b1"]
    assert store.screen_messages(2, "a1") == []   # чужие сообщения не раскрываем
    assert store.screen_messages(1, "unknown") == []

    store.forget_messages(["a1"])
    assert store.screen_messages(1, "a2") == ["a2"]
