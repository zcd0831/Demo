"""游戏库：每个游戏一个数据目录，元数据以 meta.json 持久化。"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, field_validator

DEFAULT_GAME_TITLE = "未命名游戏"
MAX_TITLE_LENGTH = 80

# 游戏标识同时用作目录名：只允许 URL 安全字符，杜绝路径分隔符与穿越。
GAME_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

_META_FILENAME = "meta.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace(
        "+00:00", "Z"
    )


@dataclass(slots=True)
class Game:
    """一个游戏的元数据；时区统一为 UTC，序列化为 ISO 8601。"""

    id: str
    title: str
    created_at: str
    updated_at: str

    def to_meta(self) -> dict[str, str]:
        return {
            "id": self.id,
            "title": self.title,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }


def _game_payload(game: Game, *, running: bool) -> dict[str, Any]:
    payload: dict[str, Any] = game.to_meta()
    payload["running"] = running
    return payload


class GameNotFound(LookupError):
    """请求的游戏不存在或标识非法。"""


class GameStore:
    """内存中的游戏索引 + 磁盘目录；每个游戏在 games/{id} 下持久化。"""

    def __init__(self, data_dir: Path) -> None:
        self._games_dir = data_dir / "games"
        self._games_dir.mkdir(parents=True, exist_ok=True)
        self._games: dict[str, Game] = {}
        self._lock = threading.Lock()
        self._load()

    def _load(self) -> None:
        """启动时扫描 games/ 重建索引；无法识别的目录跳过而不是让启动失败。"""
        for directory in sorted(self._games_dir.iterdir()):
            game = self._read_game(directory)
            if game is not None:
                self._games[game.id] = game

    def _read_game(self, directory: Path) -> Game | None:
        # 只认 games/ 下的真实目录；符号链接等一律跳过。
        if directory.is_symlink() or not directory.is_dir():
            return None
        game_id = directory.name
        if not self._is_valid_id(game_id):
            return None
        try:
            raw = json.loads((directory / _META_FILENAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(raw, dict) or raw.get("id") != game_id:
            return None
        title = raw.get("title")
        created_at = raw.get("createdAt")
        updated_at = raw.get("updatedAt")
        if not (
            isinstance(title, str)
            and isinstance(created_at, str)
            and isinstance(updated_at, str)
        ):
            return None
        if not title.strip() or len(title) > MAX_TITLE_LENGTH:
            return None
        if not created_at or not updated_at:
            return None
        return Game(id=game_id, title=title, created_at=created_at, updated_at=updated_at)

    def create(self) -> Game:
        with self._lock:
            game_id = self._new_id()
            directory = self._game_dir(game_id)
            directory.mkdir(parents=True, exist_ok=False)
            now = _now_iso()
            game = Game(id=game_id, title=DEFAULT_GAME_TITLE, created_at=now, updated_at=now)
            try:
                self._write_meta(game)
            except OSError:
                shutil.rmtree(directory, ignore_errors=True)
                raise
            self._games[game_id] = game
            return game

    def rename(self, game_id: str, title: str) -> Game:
        with self._lock:
            current = self._games.get(game_id) if self._is_valid_id(game_id) else None
            if current is None:
                raise GameNotFound(game_id)
            updated = Game(
                id=current.id,
                title=title,
                created_at=current.created_at,
                updated_at=_now_iso(),
            )
            self._write_meta(updated)
            self._games[game_id] = updated
            return updated

    def delete(self, game_id: str) -> None:
        with self._lock:
            game = self._games.get(game_id) if self._is_valid_id(game_id) else None
            if game is None:
                raise GameNotFound(game_id)
            directory = self._game_dir(game.id)
            if directory.exists():
                shutil.rmtree(directory)
            self._games.pop(game_id, None)

    def list(self) -> list[Game]:
        with self._lock:
            return sorted(
                self._games.values(),
                key=lambda game: (game.created_at, game.id),
                reverse=True,
            )

    def get(self, game_id: str) -> Game:
        game = self._games.get(game_id) if self._is_valid_id(game_id) else None
        if game is None:
            raise GameNotFound(game_id)
        return game

    def directory(self, game_id: str) -> Path:
        """返回已存在游戏的数据目录；未知游戏抛出 GameNotFound。"""
        self.get(game_id)
        return self._game_dir(game_id)

    @staticmethod
    def _is_valid_id(game_id: str) -> bool:
        return bool(GAME_ID_PATTERN.fullmatch(game_id))

    def _new_id(self) -> str:
        # 不可猜的随机标识：后续预览地址直接依赖它。
        for _ in range(16):
            game_id = secrets.token_urlsafe(12)
            if (
                GAME_ID_PATTERN.fullmatch(game_id)
                and game_id not in self._games
                and not self._game_dir(game_id).exists()
            ):
                return game_id
        raise RuntimeError("无法生成唯一的游戏标识")

    def _game_dir(self, game_id: str) -> Path:
        if not GAME_ID_PATTERN.fullmatch(game_id):
            raise ValueError(f"非法游戏标识：{game_id!r}")
        return self._games_dir / game_id

    def _write_meta(self, game: Game) -> None:
        directory = self._game_dir(game.id)
        tmp_path = directory / f".{_META_FILENAME}.{secrets.token_hex(4)}.tmp"
        content = json.dumps(game.to_meta(), ensure_ascii=False, indent=2) + "\n"
        try:
            tmp_path.write_text(content, encoding="utf-8")
            os.replace(tmp_path, directory / _META_FILENAME)
        finally:
            tmp_path.unlink(missing_ok=True)


class RenamePayload(BaseModel):
    title: str

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("标题不能为空。")
        if len(cleaned) > MAX_TITLE_LENGTH:
            raise ValueError(f"标题最长 {MAX_TITLE_LENGTH} 个字符。")
        if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
            raise ValueError("标题不能包含控制字符。")
        return cleaned


def create_games_router(
    store: GameStore,
    *,
    is_running: Callable[[str], bool] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/games", tags=["games"])
    running = is_running or (lambda _game_id: False)

    @router.post("", status_code=201)
    def create_game() -> dict[str, Any]:
        game = store.create()
        return _game_payload(game, running=running(game.id))

    @router.get("")
    def list_games() -> dict[str, Any]:
        return {
            "games": [
                _game_payload(game, running=running(game.id))
                for game in store.list()
            ]
        }

    @router.get("/{game_id}")
    def get_game(game_id: str) -> dict[str, Any]:
        game = _require_game(store, game_id)
        return _game_payload(game, running=running(game.id))

    @router.patch("/{game_id}")
    def rename_game(game_id: str, payload: RenamePayload) -> dict[str, Any]:
        try:
            game = store.rename(game_id, payload.title)
        except GameNotFound as exc:
            raise HTTPException(status_code=404, detail="游戏不存在") from exc
        return _game_payload(game, running=running(game.id))

    @router.delete("/{game_id}", status_code=204)
    def delete_game(game_id: str) -> Response:
        try:
            store.delete(game_id)
        except GameNotFound as exc:
            raise HTTPException(status_code=404, detail="游戏不存在") from exc
        return Response(status_code=204)

    return router


def _require_game(store: GameStore, game_id: str) -> Game:
    try:
        return store.get(game_id)
    except GameNotFound as exc:
        raise HTTPException(status_code=404, detail="游戏不存在") from exc
