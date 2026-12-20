import sqlite3
import time

from bot_app.storage import Store


def test_sent_deliveries_are_removed_and_pending_index_exists(tmp_path):
    store = Store(tmp_path / "state.db")
    store.enqueue("one", 10, {"text": "x"})
    assert len(store.pending()) == 1
    assert store.take_delivery("one")
    store.delivery_status("one", "sent")
    assert store.delivery_counts() == {}
    indexes = {r["name"] for r in store.db.execute("PRAGMA index_list(deliveries)")}
    assert "idx_deliveries_status_available" in indexes
    store.close()


def test_cleanup_expires_events_claims_and_old_failed_deliveries(tmp_path):
    store = Store(tmp_path / "state.db")
    store.begin_event("old-event")
    store.claim("old-claim", 1)
    store.enqueue("old-failed", 1, {})
    store.take_delivery("old-failed")
    store.delivery_status("old-failed", "failed")
    old = time.time() - 40 * 86400
    with store.db:
        store.db.execute("UPDATE events SET created=? WHERE id='old-event'", (old,))
        store.db.execute("UPDATE claims SET created=? WHERE resource='old-claim'", (old,))
        store.db.execute("UPDATE deliveries SET updated=? WHERE id='old-failed'", (old,))
    store.cleanup()
    assert store.db.execute("SELECT 1 FROM events WHERE id='old-event'").fetchone() is None
    assert store.db.execute("SELECT 1 FROM claims WHERE resource='old-claim'").fetchone() is None
    assert store.db.execute("SELECT 1 FROM deliveries WHERE id='old-failed'").fetchone() is None
    store.close()


def test_legacy_state_database_migrates_timestamps(tmp_path):
    path = tmp_path / "legacy.db"
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE events(id TEXT PRIMARY KEY);
        CREATE TABLE claims(resource TEXT PRIMARY KEY, owner INTEGER NOT NULL, result TEXT);
    """)
    db.execute("INSERT INTO events VALUES('event')")
    db.execute("INSERT INTO claims(resource,owner) VALUES('claim',1)")
    db.commit()
    db.close()

    store = Store(path)
    assert "created" in {r["name"] for r in store.db.execute("PRAGMA table_info(events)")}
    assert "created" in {r["name"] for r in store.db.execute("PRAGMA table_info(claims)")}
    assert store.db.execute("SELECT created FROM events").fetchone()["created"] > 0
    store.close()
