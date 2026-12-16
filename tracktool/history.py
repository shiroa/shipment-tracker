"""本地查询历史、关注列表与查询健康指标。"""
from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import fields
from datetime import datetime
from pathlib import Path

from .export import tracking_payload
from .models import TrackRecord, TrackStatus


def default_history_path() -> Path:
    return Path(__file__).resolve().parent.parent / "output" / "tracktool_history.db"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class HistoryStore:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path or default_history_path())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript("""
                CREATE TABLE IF NOT EXISTS queries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    query_id TEXT NOT NULL,
                    source_key TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    eta TEXT NOT NULL,
                    vessel_voyage TEXT NOT NULL,
                    latest_status TEXT NOT NULL,
                    latest_location TEXT NOT NULL,
                    latest_event_time TEXT NOT NULL,
                    duration_ms INTEGER NOT NULL,
                    cache_hit INTEGER NOT NULL,
                    error_kind TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    queried_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_queries_time ON queries(queried_at DESC);
                CREATE INDEX IF NOT EXISTS idx_queries_id ON queries(query_id, source_key);
                CREATE TABLE IF NOT EXISTS watchlist (
                    query_id TEXT NOT NULL,
                    source_key TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(query_id, source_key)
                );
            """)
            self._conn.commit()

    @staticmethod
    def _json(rec: TrackRecord) -> str:
        return json.dumps(tracking_payload([rec])["records"][0], ensure_ascii=False)

    @staticmethod
    @staticmethod
    def _row_dict(row: sqlite3.Row) -> dict:
        return {k: row[k] for k in row.keys() if k != "record_json"}

    def add_record(self, rec: TrackRecord) -> None:
        with self._lock:
            self._conn.execute("""
                INSERT INTO queries (
                    query_id, source_key, source_name, status, eta, vessel_voyage,
                    latest_status, latest_location, latest_event_time, duration_ms,
                    cache_hit, error_kind, record_json, queried_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                rec.query_id, rec.source_key, rec.source_name, rec.status.value, rec.eta,
                rec.vessel_voyage, rec.latest_status, rec.latest_location, rec.latest_event_time,
                rec.query_duration_ms, int(rec.cache_hit), rec.error_kind, self._json(rec), _now(),
            ))
            self._conn.commit()

    def history(self, limit: int = 200, text: str = "", status: str = "") -> list[dict]:
        clauses, params = [], []
        if text:
            clauses.append("(query_id LIKE ? OR vessel_voyage LIKE ? OR latest_location LIKE ?)")
            params.extend([f"%{text}%"] * 3)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM queries{where} ORDER BY id DESC LIMIT ?",
                (*params, max(1, min(int(limit), 5000))),
            ).fetchall()
        return [self._row_dict(row) for row in rows]

    def latest_records(self, limit: int = 1000) -> list[TrackRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT record_json FROM queries ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        records, seen = [], set()
        field_names = {f.name for f in fields(TrackRecord)}
        for row in rows:
            data = json.loads(row["record_json"])
            kwargs = {k: v for k, v in data.items() if k in field_names}
            kwargs["status"] = TrackStatus(kwargs["status"])
            rec = TrackRecord(**kwargs)
            key = (rec.source_key, rec.query_id)
            if key in seen:
                continue
            seen.add(key)
            records.append(rec)
        return records

    def summary(self) -> dict:
        records = self.latest_records()
        return {
            "total": len(records),
            "arrived": sum(r.status is TrackStatus.OK_ARRIVED for r in records),
            "scheduled": sum(r.status is TrackStatus.OK_SCHEDULED for r in records),
            "errors": sum(r.status is TrackStatus.ERROR for r in records),
            "transshipments": sum(r.transshipment_count > 0 for r in records),
            "eta_changed": sum("延误" in r.message or "ETA 变更" in r.message for r in records),
        }

    def health(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("""
                SELECT source_name, COUNT(*) AS queries,
                       ROUND(AVG(duration_ms), 1) AS avg_duration_ms,
                       SUM(cache_hit) AS cache_hits,
                       SUM(CASE WHEN status NOT IN ('查询失败', '未查到该单') THEN 1 ELSE 0 END) AS successes,
                       SUM(CASE WHEN status = '查询失败' THEN 1 ELSE 0 END) AS errors,
                       SUM(CASE WHEN error_kind = 'RateLimitError' THEN 1 ELSE 0 END) AS rate_limits,
                       SUM(CASE WHEN error_kind IN ('AccessDeniedError', 'WafBlocked') THEN 1 ELSE 0 END) AS access_denied
                FROM queries GROUP BY source_name ORDER BY queries DESC, source_name
            """).fetchall()
        return [dict(row) for row in rows]

    def cache_summary(self) -> dict:
        with self._lock:
            row = self._conn.execute("""
                SELECT COUNT(*) AS queries, SUM(cache_hit) AS cache_hits,
                       ROUND(AVG(duration_ms), 1) AS avg_duration_ms
                FROM queries
            """).fetchone()
        return {k: row[k] or 0 for k in row.keys()}

    def add_watch(self, rec: TrackRecord, note: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO watchlist(query_id, source_key, note, created_at) VALUES (?, ?, ?, ?)",
                (rec.query_id, rec.source_key, note, _now()),
            )
            self._conn.commit()

    def remove_watch(self, query_id: str, source_key: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM watchlist WHERE query_id = ? AND source_key = ?", (query_id, source_key)
            )
            self._conn.commit()

    def watchlist(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM watchlist ORDER BY created_at DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def clear_history(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM queries")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
