"""发消息 → run → 事件流 → 文件落盘 → 预览的 HTTP API seam 行为。"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, messages_from_dict
from pydantic import Field

from app.agent import ScriptedChatModel, build_fake_responses
from app.config import Settings
from app.main import create_app

DEFAULT_MESSAGE = "做一个接星星的小游戏"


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


def wait_until_idle(client: TestClient, game_id: str, timeout: float = 15) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/games/{game_id}")
        assert response.status_code == 200
        if response.json()["running"] is False:
            return
        time.sleep(0.02)
    raise AssertionError(f"游戏 {game_id} 的 run 超时未结束")


def read_events(tmp_path: Path, game_id: str) -> list[dict[str, Any]]:
    path = tmp_path / "data" / "games" / game_id / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def read_messages(tmp_path: Path, game_id: str) -> list:
    path = tmp_path / "data" / "games" / game_id / "messages.json"
    return messages_from_dict(json.loads(path.read_text(encoding="utf-8")))


def test_fake_mode_generates_playable_game_without_api_key(
    tmp_path: Path, password: str
) -> None:
    # 环境里只提供数据目录和口令：LLM_MODE=fake 不需要任何 OpenAI 配置。
    settings = Settings.from_env(
        {
            "GAME_AGENT_DATA_DIR": str(tmp_path / "data"),
            "APP_PASSWORD": password,
            "LLM_MODE": "fake",
        }
    )
    with TestClient(create_app(settings)) as client:
        login(client, password)
        game_id = create_game(client)

        run_id = send_message(client, game_id, DEFAULT_MESSAGE)
        wait_until_idle(client, game_id)

        game_dir = tmp_path / "data" / "games" / game_id
        index_html = (game_dir / "index.html").read_text(encoding="utf-8")
        assert "<!doctype html>" in index_html
        assert "<canvas" in index_html
        assert "开始游戏" in index_html
        assert "requestAnimationFrame" in index_html
        # 示例游戏完全自包含，不依赖外部网络资源。
        assert "http://" not in index_html
        assert "https://" not in index_html

        assert (game_dir / "events.jsonl").is_file()
        assert (game_dir / "messages.json").is_file()
        events = read_events(tmp_path, game_id)
        assert events[0]["runId"] == run_id
        started_names = [event["name"] for event in events if event["type"] == "tool.started"]
        assert started_names == [
            "list_files",
            "write_file",
            "read_file",
            "validate",
            "finish",
        ]


def test_events_are_ordered_with_increasing_seq_and_appended_to_disk(
    client: TestClient, password: str, tmp_path: Path
) -> None:
    login(client, password)
    game_id = create_game(client)

    run_id = send_message(client, game_id, DEFAULT_MESSAGE)
    wait_until_idle(client, game_id)

    events = read_events(tmp_path, game_id)
    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
    assert [event["runId"] for event in events] == [run_id] * len(events)

    types = [event["type"] for event in events]
    assert types[0] == "run.started"
    assert types[-1] == "run.finished"
    assert events[0]["content"] == DEFAULT_MESSAGE
    assert "assistant.delta" in types
    assert "tool.started" in types
    assert "tool.finished" in types
    assert "file.changed" in types

    started = [event for event in events if event["type"] == "tool.started"]
    finished = {
        event["callId"]: event for event in events if event["type"] == "tool.finished"
    }
    for event in started:
        result = finished[event["callId"]]
        assert result["seq"] > event["seq"]
        assert result["name"] == event["name"]
        assert result["ok"] is True
        assert isinstance(result["durationMs"], int) and result["durationMs"] >= 0

    write_event = next(event for event in started if event["name"] == "write_file")
    write_finished = finished[write_event["callId"]]
    file_changed = next(event for event in events if event["type"] == "file.changed")
    assert file_changed["path"] == "index.html"
    assert file_changed["summary"]
    assert file_changed["seq"] > write_finished["seq"]

    finish_event = next(event for event in started if event["name"] == "finish")
    assert events[-1]["summary"] == finish_event["args"]["summary"]
    assert events[-1]["summary"]


class RecordingModel(ScriptedChatModel):
    """记录每次模型调用收到的完整消息列表，用于验证下一轮带上了历史。"""

    seen: list[list[Any]] = Field(default_factory=list)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


def test_messages_are_persisted_and_next_round_continues_the_conversation(
    make_client, password: str, tmp_path: Path
) -> None:
    models: list[RecordingModel] = []

    def factory() -> RecordingModel:
        model = RecordingModel(responses=build_fake_responses())
        models.append(model)
        return model

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)

        send_message(client, game_id, "第一轮：做一个接星星游戏")
        wait_until_idle(client, game_id)
        first_messages = read_messages(tmp_path, game_id)
        human_messages = [m for m in first_messages if isinstance(m, HumanMessage)]
        assert [m.content for m in human_messages] == ["第一轮：做一个接星星游戏"]
        assert any(isinstance(m, ToolMessage) for m in first_messages)
        assert any(
            isinstance(m, AIMessage)
            and any(call["name"] == "write_file" for call in m.tool_calls)
            for m in first_messages
        )

        send_message(client, game_id, "第二轮：把星星改多一点")
        wait_until_idle(client, game_id)

        second_messages = read_messages(tmp_path, game_id)
        human_messages = [m for m in second_messages if isinstance(m, HumanMessage)]
        assert [m.content for m in human_messages] == [
            "第一轮：做一个接星星游戏",
            "第二轮：把星星改多一点",
        ]
        assert len(second_messages) > len(first_messages)
        # 第二轮第一次调用模型时，输入里必须已经包含第一轮的对话与工具结果。
        assert len(models) == 2
        second_run_input = models[1].seen[0]
        assert [m.content for m in second_run_input if isinstance(m, HumanMessage)] == [
            "第一轮：做一个接星星游戏",
            "第二轮：把星星改多一点",
        ]
        assert any(isinstance(m, ToolMessage) for m in second_run_input)

        events = read_events(tmp_path, game_id)
        assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
        started_runs = [event for event in events if event["type"] == "run.started"]
        assert [event["content"] for event in started_runs] == [
            "第一轮：做一个接星星游戏",
            "第二轮：把星星改多一点",
        ]
        first_finished = next(
            event for event in events if event["type"] == "run.finished"
        )
        assert started_runs[1]["seq"] > first_finished["seq"]


class GatedModel(ScriptedChatModel):
    gate: Any = None

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.gate is not None:
            assert self.gate.wait(timeout=15), "测试闸门超时"
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


def test_same_game_rejects_concurrent_message_but_games_run_in_parallel(
    make_client, password: str, tmp_path: Path
) -> None:
    gate = threading.Event()

    def factory() -> GatedModel:
        return GatedModel(responses=build_fake_responses(), gate=gate)

    with make_client(model_factory=factory) as client:
        login(client, password)
        first_game = create_game(client)
        second_game = create_game(client)

        try:
            first_run = send_message(client, first_game, "先做第一个游戏")
            duplicate = client.post(
                f"/api/games/{first_game}/messages",
                json={"content": "再发一次"},
            )
            assert duplicate.status_code == 409
            assert client.get(f"/api/games/{first_game}").json()["running"] is True

            second_run = send_message(client, second_game, "同时做第二个游戏")
            assert client.get(f"/api/games/{first_game}").json()["running"] is True
            assert client.get(f"/api/games/{second_game}").json()["running"] is True
            assert second_run != first_run
        finally:
            gate.set()

        wait_until_idle(client, first_game)
        wait_until_idle(client, second_game)

        for game_id in (first_game, second_game):
            events = read_events(tmp_path, game_id)
            assert [event["type"] for event in events].count("run.started") == 1
            assert events[-1]["type"] == "run.finished"
            assert (tmp_path / "data" / "games" / game_id / "index.html").is_file()
        assert client.get(f"/api/games/{first_game}").json()["running"] is False


def test_sse_pushes_live_events_in_order_with_matching_ids(
    client: TestClient, password: str, tmp_path: Path
) -> None:
    login(client, password)
    game_id = create_game(client)

    received: list[dict[str, Any]] = []
    event_ids: list[int] = []
    # 先建立事件流订阅，再发送消息：run.started 也不会丢。
    with client.stream("GET", f"/api/games/{game_id}/stream") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        run_id = send_message(client, game_id, DEFAULT_MESSAGE)
        for line in response.iter_lines():
            if line.startswith("id: "):
                event_ids.append(int(line[4:]))
            elif line.startswith("data: "):
                event = json.loads(line[6:])
                received.append(event)
                if event["type"] == "run.finished":
                    break

    assert received[0]["type"] == "run.started"
    assert received[0]["runId"] == run_id
    assert received[-1]["type"] == "run.finished"
    assert [event["seq"] for event in received] == list(range(1, len(received) + 1))
    assert event_ids == [event["seq"] for event in received]
    # 推送内容与落盘的 events.jsonl 一致，且 run.finished 是最后一个事件。
    assert received == read_events(tmp_path, game_id)


def test_sse_replays_persisted_events_after_given_seq(
    client: TestClient, password: str, tmp_path: Path
) -> None:
    login(client, password)
    game_id = create_game(client)
    send_message(client, game_id, DEFAULT_MESSAGE)
    wait_until_idle(client, game_id)
    stored = read_events(tmp_path, game_id)
    assert len(stored) > 1

    after_seq = stored[0]["seq"]
    received: list[dict[str, Any]] = []
    with client.stream(
        "GET", f"/api/games/{game_id}/stream", params={"afterSeq": after_seq}
    ) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line.startswith("data: "):
                event = json.loads(line[6:])
                received.append(event)
                if event["type"] == "run.finished":
                    break

    assert [event["seq"] for event in received] == [
        event["seq"] for event in stored[1:]
    ]


def test_preview_serves_game_without_login_and_sets_strict_csp(
    client: TestClient, password: str, tmp_path: Path
) -> None:
    login(client, password)
    game_id = create_game(client)
    send_message(client, game_id, DEFAULT_MESSAGE)
    wait_until_idle(client, game_id)

    # 预览不要求登录：清掉 cookie 后仍可访问。
    client.cookies.clear()
    response = client.get(f"/preview/{game_id}/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    csp = response.headers["content-security-policy"]
    assert "script-src 'self' 'unsafe-inline'" in csp
    assert "style-src 'self' 'unsafe-inline'" in csp
    assert "img-src 'self' data: blob:" in csp
    assert "media-src 'self' data: blob:" in csp
    assert "connect-src 'none'" in csp
    assert "base-uri 'none'" in csp
    assert "form-action 'none'" in csp
    assert "<canvas" in response.text
    assert "开始游戏" in response.text

    assert client.get(f"/preview/{game_id}/index.html").status_code == 200
    assert client.get(f"/preview/{game_id}/missing.html").status_code == 404
    # 后端内部文件不可通过预览读取。
    assert client.get(f"/preview/{game_id}/messages.json").status_code == 404
    assert client.get(f"/preview/{game_id}/events.jsonl").status_code == 404
    assert client.get(f"/preview/{game_id}/meta.json").status_code == 404


def test_messages_and_stream_require_login(
    client: TestClient, password: str
) -> None:
    login(client, password)
    game_id = create_game(client)
    assert client.post("/api/auth/logout").status_code == 204

    send = client.post(f"/api/games/{game_id}/messages", json={"content": "你好"})
    stream = client.get(f"/api/games/{game_id}/stream")

    assert send.status_code == 401
    assert stream.status_code == 401
    assert client.get(f"/api/games/{game_id}").status_code == 401


@pytest.mark.parametrize("content", ["", "   ", "\n\t"])
def test_empty_message_is_rejected(client: TestClient, password: str, content: str) -> None:
    login(client, password)
    game_id = create_game(client)

    response = client.post(f"/api/games/{game_id}/messages", json={"content": content})

    assert response.status_code == 422
