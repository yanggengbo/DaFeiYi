"""翻译历史存储（SQLite）。"""
from __future__ import annotations

import csv
import sqlite3
import time
from pathlib import Path
from typing import Any

from ..respath import default_history_path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    mode TEXT NOT NULL,
    src TEXT NOT NULL,
    dst TEXT NOT NULL,
    source_text TEXT NOT NULL,
    translated_text TEXT NOT NULL,
    engine TEXT NOT NULL,
    thumbnail BLOB
);
CREATE INDEX IF NOT EXISTS idx_history_ts ON history(ts DESC);
"""


class HistoryStore:
    def __init__(self, db_path: str | Path | None = None):
        self.path = Path(db_path) if db_path else default_history_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        return conn

    def add(
        self,
        mode: str,
        src: str,
        dst: str,
        source_text: str,
        translated_text: str,
        engine: str,
        thumbnail_png: bytes | None = None,
    ) -> int:
        try:
            with self._connect() as conn:
                cursor = conn.execute(
                    "INSERT INTO history (ts, mode, src, dst, source_text, translated_text, "
                    "engine, thumbnail) VALUES (?,?,?,?,?,?,?,?)",
                    (
                        time.time(),
                        mode,
                        src,
                        dst,
                        source_text,
                        translated_text,
                        engine,
                        thumbnail_png,
                    ),
                )
                return int(cursor.lastrowid or 0)
        except sqlite3.Error:
            return 0

    def list(self, limit: int = 200, offset: int = 0, query: str = "") -> list[dict[str, Any]]:
        sql = (
            "SELECT id, ts, mode, src, dst, source_text, translated_text, engine "
            "FROM history"
        )
        params: list[Any] = []
        if query:
            sql += " WHERE source_text LIKE ? OR translated_text LIKE ?"
            like = f"%{query}%"
            params.extend([like, like])
        sql += " ORDER BY ts DESC LIMIT ? OFFSET ?"
        params.extend([max(1, int(limit)), max(0, int(offset))])
        try:
            with self._connect() as conn:
                rows = conn.execute(sql, params).fetchall()
            return [dict(row) for row in rows]
        except sqlite3.Error:
            return []

    def count(self, query: str = "") -> int:
        sql = "SELECT COUNT(*) AS n FROM history"
        params: list[Any] = []
        if query:
            sql += " WHERE source_text LIKE ? OR translated_text LIKE ?"
            like = f"%{query}%"
            params.extend([like, like])
        try:
            with self._connect() as conn:
                row = conn.execute(sql, params).fetchone()
            return int(row["n"]) if row else 0
        except sqlite3.Error:
            return 0

    def delete(self, entry_id: int) -> None:
        try:
            with self._connect() as conn:
                conn.execute("DELETE FROM history WHERE id = ?", (int(entry_id),))
        except sqlite3.Error:
            pass

    def clear(self) -> None:
        try:
            with self._connect() as conn:
                conn.execute("DELETE FROM history")
        except sqlite3.Error:
            pass

    def export_csv(self, target: str | Path) -> int:
        rows = self.list(limit=1_000_000)
        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                ["时间", "模式", "源语言", "目标语言", "原文", "译文", "引擎"]
            )
            for row in rows:
                writer.writerow(
                    [
                        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row["ts"])),
                        row["mode"],
                        row["src"],
                        row["dst"],
                        row["source_text"],
                        row["translated_text"],
                        row["engine"],
                    ]
                )
        return len(rows)
