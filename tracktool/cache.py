"""查询结果的进程内短期缓存,减少同票重复访问官网。"""
from __future__ import annotations

import threading
import time
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from .models import TrackRecord, TrackStatus


@dataclass
class _Entry:
    record: TrackRecord
    created: float
    stored_at: str


class ResultCache:
    DEFAULT_TTL = {
        TrackStatus.OK_ARRIVED: 3600.0,
        TrackStatus.OK_SCHEDULED: 600.0,
        TrackStatus.NO_ARRIVAL: 600.0,
    }

    def __init__(self, ttl_by_status: dict[TrackStatus, float] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self._ttl = dict(ttl_by_status or self.DEFAULT_TTL)
        self._clock = clock
        self._entries: dict[tuple[str, str], _Entry] = {}
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self.writes = 0

    @staticmethod
    def _key(source_key: str, sid: str) -> tuple[str, str]:
        return source_key.strip().lower(), sid.strip().upper()

    def get(self, source_key: str, sid: str) -> TrackRecord | None:
        key = self._key(source_key, sid)
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self.misses += 1
                return None
            age = max(0.0, now - entry.created)
            ttl = self._ttl.get(entry.record.status, 0.0)
            if age >= ttl:
                self._entries.pop(key, None)
                self.misses += 1
                return None
            rec = deepcopy(entry.record)
            self.hits += 1
        rec.cache_hit = True
        rec.cache_stored_at = entry.stored_at
        rec.query_duration_ms = 0
        rec.error_kind = ""
        rec.message = f"本地缓存({int(age)} 秒前) · {rec.message}" if rec.message else "本地缓存"
        return rec

    def put(self, source_key: str, sid: str, record: TrackRecord) -> None:
        if record.status not in self._ttl:
            return
        stored = deepcopy(record)
        stored.cache_hit = False
        stored.cache_stored_at = ""
        entry = _Entry(
            record=stored,
            created=self._clock(),
            stored_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        )
        with self._lock:
            self._entries[self._key(source_key, sid)] = entry
            self.writes += 1

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self.hits = self.misses = self.writes = 0


RESULT_CACHE = ResultCache()
