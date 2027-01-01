"""共享的 HTTP API 测试辅助：登录、新建游戏、发消息、等待 run 结束与读取事件。"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient


def read_events(tmp_path: Path, game_id: str) -> list[dict[str, Any]]:
    path = tmp_path / "data" / "games" / game_id / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def wait_for_event(
    tmp_path: Path,
    game_id: str,
    predicate: Callable[[dict[str, Any]], bool],
    timeout: float = 15,
) -> dict[str, Any]:
    """轮询持久化事件，等某个事件出现；事件先落盘再被 SSE 推送。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        events_path = tmp_path / "data" / "games" / game_id / "events.jsonl"
        if events_path.is_file():
            for event in read_events(tmp_path, game_id):
                if predicate(event):
                    return event
        time.sleep(0.02)
    raise AssertionError(f"游戏 {game_id} 等待事件超时")


def login(client: TestClient, password: str) -> None:
    response = client.post("/api/auth/login", json={"password": password})
    assert response.status_code == 204


def create_game(client: TestClient) -> str:
    response = client.post("/api/games")
    assert response.status_code == 201
    return response.json()["id"]


def send_message(client: TestClient, game_id: str, content: str) -> str:
    response = client.post(f"/api/games/{game_id}/messages", json={"content": content})
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body.get("runId"), str) and body["runId"]
    return body["runId"]


def wait_until_idle(client: TestClient, game_id: str, timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/games/{game_id}")
        assert response.status_code == 200
        if response.json()["running"] is False:
            return
        time.sleep(0.02)
    raise AssertionError(f"游戏 {game_id} 的 run 超时未结束")
