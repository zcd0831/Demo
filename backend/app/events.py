"""按游戏追加事件的日志：events.jsonl 与内存镜像。

每个事件带该游戏内自增的 ``seq``。事件日志是时间线的唯一事实来源：
所有 run 的推进都逐条追加到这里，SSE 只是在它之上做实时推送。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

EVENTS_FILENAME = "events.jsonl"


class EventLog:
    """每个游戏一个追加式事件流；进程内保留镜像便于 SSE 轮询。"""

    def __init__(self, games_dir: Path) -> None:
        self._games_dir = games_dir
        self._events: dict[str, list[dict[str, Any]]] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._meta_lock = threading.Lock()

    def append(self, game_id: str, event: dict[str, Any]) -> dict[str, Any]:
        """追加一条事件并返回带 seq 的完整记录。"""
        lock = self._lock_for(game_id)
        with lock:
            events = self._load_unlocked(game_id)
            seq = (events[-1]["seq"] if events else 0) + 1
            record: dict[str, Any] = {"seq": seq, **event}
            line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
            path = self._path(game_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line)
            events.append(record)
            return record

    def list_after(self, game_id: str, after_seq: int) -> list[dict[str, Any]]:
        """返回 seq 大于 after_seq 的事件快照。"""
        lock = self._lock_for(game_id)
        with lock:
            events = self._load_unlocked(game_id)
            return [dict(event) for event in events if event["seq"] > after_seq]

    def last_seq(self, game_id: str) -> int:
        lock = self._lock_for(game_id)
        with lock:
            events = self._load_unlocked(game_id)
            return events[-1]["seq"] if events else 0

    def _lock_for(self, game_id: str) -> threading.Lock:
        with self._meta_lock:
            lock = self._locks.get(game_id)
            if lock is None:
                lock = threading.Lock()
                self._locks[game_id] = lock
            return lock

    def _load_unlocked(self, game_id: str) -> list[dict[str, Any]]:
        cached = self._events.get(game_id)
        if cached is not None:
            return cached
        events: list[dict[str, Any]] = []
        try:
            lines = self._path(game_id).read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except ValueError:
                # 损坏的行（例如进程被强杀写出半行）跳过，不让时间线整体失效。
                continue
            if isinstance(event, dict) and isinstance(event.get("seq"), int):
                events.append(event)
        self._events[game_id] = events
        return events

    def _path(self, game_id: str) -> Path:
        return self._games_dir / game_id / EVENTS_FILENAME
