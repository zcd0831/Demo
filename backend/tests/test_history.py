"""事件历史、SSE 断线续传与进程重启恢复：HTTP API seam 上的行为测试。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    ToolMessage,
    messages_to_dict,
)
from pydantic import Field

from app.agent import ScriptedChatModel, build_fake_responses

FIRST_MESSAGE = "第一轮：做一个接星星的小游戏"
SECOND_MESSAGE = "第二轮：再加一个计时器"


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


def wait_until_idle(client: TestClient, game_id: str, timeout: float = 20) -> None:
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
    from langchain_core.messages import messages_from_dict

    path = tmp_path / "data" / "games" / game_id / "messages.json"
    return messages_from_dict(json.loads(path.read_text(encoding="utf-8")))


def test_events_endpoint_returns_persisted_history_with_after_seq(
    client: TestClient, password: str, tmp_path: Path
) -> None:
    login(client, password)
    game_id = create_game(client)

    empty = client.get(f"/api/games/{game_id}/events")
    assert empty.status_code == 200
    assert empty.json() == {"events": []}

    send_message(client, game_id, FIRST_MESSAGE)
    wait_until_idle(client, game_id)

    response = client.get(f"/api/games/{game_id}/events")
    assert response.status_code == 200
    events = response.json()["events"]
    stored = read_events(tmp_path, game_id)
    assert events == stored
    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
    assert events[0]["type"] == "run.started"
    assert events[0]["content"] == FIRST_MESSAGE
    assert events[-1]["type"] == "run.finished"

    # afterSeq 只返回严格大于该序号的事件，保持升序。
    cut = events[2]["seq"]
    tail = client.get(
        f"/api/games/{game_id}/events", params={"afterSeq": cut}
    ).json()["events"]
    assert tail == events[3:]
    assert [event["seq"] for event in tail] == [
        event["seq"] for event in events if event["seq"] > cut
    ]
    # afterSeq 超过最后一条事件时返回空历史。
    beyond = client.get(
        f"/api/games/{game_id}/events", params={"afterSeq": events[-1]["seq"]}
    ).json()["events"]
    assert beyond == []


def test_events_endpoint_requires_login_and_rejects_unknown_game(
    client: TestClient, password: str
) -> None:
    login(client, password)
    game_id = create_game(client)

    assert client.get("/api/games/unknown-game-id/events").status_code == 404
    assert client.get("/api/games/AAAAAAAAAAAAAAAA/events").status_code == 404

    assert client.post("/api/auth/logout").status_code == 204
    assert client.get(f"/api/games/{game_id}/events").status_code == 401


def test_stream_replays_history_after_last_event_id_header(
    client: TestClient, password: str, tmp_path: Path
) -> None:
    login(client, password)
    game_id = create_game(client)
    send_message(client, game_id, FIRST_MESSAGE)
    wait_until_idle(client, game_id)
    stored = read_events(tmp_path, game_id)
    assert len(stored) > 3

    last_event_id = stored[1]["seq"]
    received: list[dict[str, Any]] = []
    event_ids: list[int] = []
    with client.stream(
        "GET",
        f"/api/games/{game_id}/stream",
        params={"afterSeq": 0},
        headers={"Last-Event-ID": str(last_event_id)},
    ) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line.startswith("id: "):
                event_ids.append(int(line[4:]))
            elif line.startswith("data: "):
                event = json.loads(line[6:])
                received.append(event)
                if event["type"] == "run.finished":
                    break

    # Last-Event-ID 与 afterSeq 取更靠后的进度：既不重发旧事件，也不遗漏。
    assert [event["seq"] for event in received] == [
        event["seq"] for event in stored if event["seq"] > last_event_id
    ]
    assert event_ids == [event["seq"] for event in received]


def test_stream_replays_full_history_then_pushes_live_run_without_duplicates(
    client: TestClient, password: str, tmp_path: Path
) -> None:
    login(client, password)
    game_id = create_game(client)
    send_message(client, game_id, FIRST_MESSAGE)
    wait_until_idle(client, game_id)
    first_run_events = read_events(tmp_path, game_id)

    # 从 seq 0 开始订阅：先补发第一轮的全部历史，再接上第二轮的实时事件。
    received: list[dict[str, Any]] = []
    event_ids: list[int] = []
    with client.stream(
        "GET", f"/api/games/{game_id}/stream", params={"afterSeq": 0}
    ) as response:
        assert response.status_code == 200
        run_id = send_message(client, game_id, SECOND_MESSAGE)
        for line in response.iter_lines():
            if line.startswith("id: "):
                event_ids.append(int(line[4:]))
            elif line.startswith("data: "):
                event = json.loads(line[6:])
                received.append(event)
                if event["type"] == "run.finished" and event.get("runId") == run_id:
                    break

    full = read_events(tmp_path, game_id)
    assert received == full
    assert [event["seq"] for event in received] == list(range(1, len(full) + 1))
    assert event_ids == [event["seq"] for event in received]
    assert [event["seq"] for event in received[: len(first_run_events)]] == [
        event["seq"] for event in first_run_events
    ]
    second_start = next(
        event
        for event in received
        if event["type"] == "run.started" and event["runId"] == run_id
    )
    assert second_start["content"] == SECOND_MESSAGE
    assert received[-1]["runId"] == run_id


class RecordingModel(ScriptedChatModel):
    seen: list[list[Any]] = Field(default_factory=list)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


def test_restart_preserves_completed_game_messages_history_and_allows_continue(
    make_client, password: str, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    with make_client(data_dir=data_dir) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, FIRST_MESSAGE)
        wait_until_idle(client, game_id)
        first_events = client.get(f"/api/games/{game_id}/events").json()["events"]

    # 同一数据目录重启：会话失效需要重新登录，游戏、消息与事件历史都还在。
    with make_client(data_dir=data_dir) as client:
        login(client, password)
        games = client.get("/api/games").json()["games"]
        assert [game["id"] for game in games] == [game_id]
        assert games[0]["running"] is False

        restored = client.get(f"/api/games/{game_id}/events").json()["events"]
        assert restored == first_events
        assert client.get(f"/api/games/{game_id}").json()["running"] is False
        messages = read_messages(tmp_path, game_id)
        assert any(
            isinstance(message, HumanMessage) and message.content == FIRST_MESSAGE
            for message in messages
        )

        # 重启后可以继续同一游戏的对话，事件序号接着历史继续递增。
        send_message(client, game_id, SECOND_MESSAGE)
        wait_until_idle(client, game_id)
        after = client.get(f"/api/games/{game_id}/events").json()["events"]
        assert after[: len(first_events)] == first_events
        assert [event["seq"] for event in after] == list(range(1, len(after) + 1))
        assert after[-1]["type"] == "run.finished"
        assert [event["content"] for event in after if event["type"] == "run.started"] == [
            FIRST_MESSAGE,
            SECOND_MESSAGE,
        ]
        messages = read_messages(tmp_path, game_id)
        assert [
            message.content
            for message in messages
            if isinstance(message, HumanMessage)
        ] == [FIRST_MESSAGE, SECOND_MESSAGE]


def test_restart_recovers_interrupted_run_as_failed_and_allows_next_message(
    make_client, password: str, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    with make_client(data_dir=data_dir) as client:
        login(client, password)
        game_id = create_game(client)

    # 模拟进程在 run 中途被杀：事件只有 run.started/tool.started，消息状态
    # 里留着一条缺少配对工具结果的 AIMessage，磁盘上没有终态事件。
    game_dir = data_dir / "games" / game_id
    interrupted_events = [
        {
            "seq": 1,
            "type": "run.started",
            "runId": "run_interrupted",
            "content": FIRST_MESSAGE,
        },
        {
            "seq": 2,
            "type": "tool.started",
            "runId": "run_interrupted",
            "callId": "call_write",
            "name": "write_file",
            "args": {"path": "index.html"},
        },
    ]
    (game_dir / "events.jsonl").write_text(
        "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in interrupted_events),
        encoding="utf-8",
    )
    (game_dir / "messages.json").write_text(
        json.dumps(
            messages_to_dict(
                [
                    HumanMessage(content=FIRST_MESSAGE),
                    AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "write_file",
                                "args": {"path": "index.html", "content": "<html></html>"},
                                "id": "call_write",
                                "type": "tool_call",
                            }
                        ],
                    ),
                ]
            ),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    models: list[RecordingModel] = []

    def factory() -> RecordingModel:
        model = RecordingModel(responses=build_fake_responses())
        models.append(model)
        return model

    with make_client(data_dir=data_dir, model_factory=factory) as client:
        login(client, password)

        # 重启前中断的 run 不再显示为运行中。
        assert client.get(f"/api/games/{game_id}").json()["running"] is False

        events = client.get(f"/api/games/{game_id}/events").json()["events"]
        assert [event["seq"] for event in events] == [1, 2, 3]
        assert events[:2] == interrupted_events
        assert events[-1]["type"] == "run.failed"
        assert events[-1]["runId"] == "run_interrupted"
        assert events[-1]["error"]

        # 用户可以直接继续发消息；未配对的旧工具调用不会进入下一轮模型输入。
        send_message(client, game_id, SECOND_MESSAGE)
        wait_until_idle(client, game_id)

        assert len(models) == 1
        next_input = models[0].seen[0]
        assert not any(
            isinstance(message, AIMessage)
            and any(call["id"] == "call_write" for call in message.tool_calls)
            for message in next_input
        )
        assert not any(
            isinstance(message, ToolMessage) and message.tool_call_id == "call_write"
            for message in next_input
        )
        assert [
            message.content
            for message in next_input
            if isinstance(message, HumanMessage)
        ] == [FIRST_MESSAGE, SECOND_MESSAGE]

        after = client.get(f"/api/games/{game_id}/events").json()["events"]
        assert [event["seq"] for event in after] == list(range(1, len(after) + 1))
        assert after[-1]["type"] == "run.finished"
        assert client.get(f"/api/games/{game_id}").json()["running"] is False
