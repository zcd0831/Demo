"""共享的 HTTP API 测试辅助：登录、新建游戏、发消息与等待 run 结束。"""

from __future__ import annotations

import time

from fastapi.testclient import TestClient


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
