import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

STATUS_UNKNOWN = "unknown"
STATUS_AVAILABLE = "available"
STATUS_UNAVAILABLE = "unavailable"
STATUS_ERROR = "error"

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'not_contains',
    pattern TEXT NOT NULL DEFAULT '',
    interval INTEGER NOT NULL DEFAULT 300,
    enabled INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'unknown',
    fingerprint TEXT,
    last_checked REAL NOT NULL DEFAULT 0,
    last_notified REAL NOT NULL DEFAULT 0,
    last_error TEXT,
    error_count INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
"""


@dataclass
class Event:
    id: int
    name: str
    url: str
    mode: str
    pattern: str
    interval: int
    enabled: bool
    status: str
    fingerprint: Optional[str]
    last_checked: float
    last_notified: float
    last_error: Optional[str]
    error_count: int
    created_at: float

    def is_due(self, now: float) -> bool:
        return self.enabled and now - self.last_checked >= self.interval


class Storage:
    """Persistencia en SQLite, segura para usar desde varios hilos."""

    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def _row(self, row) -> Event:
        d = dict(row)
        d["enabled"] = bool(d["enabled"])
        return Event(**d)

    def add_event(self, name: str, url: str, mode: str, pattern: str, interval: int) -> Event:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO events (name, url, mode, pattern, interval, created_at) VALUES (?,?,?,?,?,?)",
                (name, url, mode, pattern, interval, time.time()),
            )
            self._conn.commit()
            event_id = cur.lastrowid
        return self.get_event(event_id)

    def find_event(self, name: str, url: str) -> Optional[Event]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM events WHERE name=? AND url=?", (name, url)
            ).fetchone()
        return self._row(row) if row else None

    def get_event(self, event_id: int) -> Optional[Event]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
        return self._row(row) if row else None

    def list_events(self) -> List[Event]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM events ORDER BY id").fetchall()
        return [self._row(r) for r in rows]

    def delete_event(self, event_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM events WHERE id=?", (event_id,))
            self._conn.commit()
            return cur.rowcount > 0

    _UPDATABLE = {
        "name", "url", "mode", "pattern", "interval", "enabled", "status", "fingerprint",
        "last_checked", "last_notified", "last_error", "error_count",
    }

    def update_event(self, event_id: int, **fields) -> bool:
        bad = set(fields) - self._UPDATABLE
        if bad:
            raise ValueError(f"Campos no válidos: {bad}")
        if not fields:
            return False
        if "enabled" in fields:
            fields["enabled"] = int(bool(fields["enabled"]))
        cols = ", ".join(f"{k}=?" for k in fields)
        with self._lock:
            cur = self._conn.execute(
                f"UPDATE events SET {cols} WHERE id=?", (*fields.values(), event_id)
            )
            self._conn.commit()
            return cur.rowcount > 0

    def get_value(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_value(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO kv (key, value) VALUES (?,?)", (key, value))
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
