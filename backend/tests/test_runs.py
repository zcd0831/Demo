"""发消息 → run → 事件流 → 文件落盘 → 预览的 HTTP API seam 行为。"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    ToolMessage,
    messages_from_dict,
)
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.tools import tool
from pydantic import Field

from app.agent import ScriptedChatModel, build_fake_responses, build_tools
from app.config import Settings
from app.main import create_app

DEFAULT_MESSAGE = "做一个接星星的小游戏"
MINIMAL_HTML = (
    "<!doctype html><html><head><title>工具中间件</title></head>"
    "<body><canvas></canvas></body></html>"
)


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


def wait_for_event(
    tmp_path: Path,
    game_id: str,
    predicate: Any,
    timeout: float = 15,
) -> dict[str, Any]:
    """轮询持久化事件，等某个事件出现；事件先落盘再被 SSE 推送。"""
    deadline = time.monotonic() + timeout
    events_path = tmp_path / "data" / "games" / game_id / "events.jsonl"
    while time.monotonic() < deadline:
        if events_path.is_file():
            for event in read_events(tmp_path, game_id):
                if predicate(event):
                    return event
        time.sleep(0.02)
    raise AssertionError(f"游戏 {game_id} 等待事件超时")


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
        first_line: str | None = None
        for line in response.iter_lines():
            if first_line is None:
                first_line = line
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
    # 建连后先发注释帧，反向代理/浏览器无需等业务事件即可完成连接建立。
    assert first_line == ": connected"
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


class SlowStreamingModel(ScriptedChatModel):
    """先输出一段旁白，然后挂起，直到被取消或超时。"""

    started: Any = None

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        if self.started is not None:
            self.started.set()
        yield ChatGenerationChunk(message=AIMessageChunk(content="正在构思游戏…"))
        await asyncio.sleep(30)
        yield ChatGenerationChunk(message=AIMessageChunk(content="完成"))


def test_cancel_stops_streaming_model_and_discards_incomplete_assistant_message(
    make_client, password: str, tmp_path: Path
) -> None:
    started = threading.Event()
    models: list[Any] = []

    def factory() -> Any:
        if not models:
            model: Any = SlowStreamingModel(responses=[], started=started)
        else:
            model = RecordingModel(responses=build_fake_responses())
        models.append(model)
        return model

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)
        run_id = send_message(client, game_id, "第一轮：做一个赛车游戏")
        assert started.wait(timeout=15), "模型流式调用没有开始"

        cancelling = client.post(f"/api/games/{game_id}/cancel")
        assert cancelling.status_code == 204
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert events[-1]["type"] == "run.cancelled"
        assert events[-1]["runId"] == run_id
        assert not any(event["type"] == "run.finished" for event in events)
        assert client.get(f"/api/games/{game_id}").json()["running"] is False

        # 未完成的流式助手消息被丢弃，本轮用户消息保留。
        messages = read_messages(tmp_path, game_id)
        assert [m.content for m in messages if isinstance(m, HumanMessage)] == [
            "第一轮：做一个赛车游戏"
        ]
        assert not any(isinstance(m, AIMessage) for m in messages)

        # 停止后可以立即继续发消息，下一轮上下文带上被停止那轮的用户消息。
        send_message(client, game_id, "第二轮：继续")
        wait_until_idle(client, game_id)
        assert len(models) == 2
        next_run_input = models[1].seen[0]
        assert [m.content for m in next_run_input if isinstance(m, HumanMessage)] == [
            "第一轮：做一个赛车游戏",
            "第二轮：继续",
        ]
        assert read_events(tmp_path, game_id)[-1]["type"] == "run.finished"


def test_cancel_waits_for_issued_tool_step_then_stops(
    make_client, password: str, tmp_path: Path
) -> None:
    gate = threading.Event()
    models: list[Any] = []

    def tools_factory(game_dir: Path):
        tools, state = build_tools(game_dir)

        @tool
        async def slow_tool() -> str:
            """等待测试放行的慢工具。"""
            await asyncio.to_thread(gate.wait, 15)
            return "slow_done"

        return [*tools, slow_tool], state

    def factory() -> Any:
        model = RecordingModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "slow_tool",
                            "args": {},
                            "id": "call_slow",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="下一轮模型不应被调用"),
            ]
        )
        models.append(model)
        return model

    with make_client(model_factory=factory, tools_factory=tools_factory) as client:
        login(client, password)
        game_id = create_game(client)
        run_id = send_message(client, game_id, "第一轮：做一个游戏")
        wait_for_event(
            tmp_path,
            game_id,
            lambda event: event["type"] == "tool.started"
            and event["name"] == "slow_tool",
        )

        cancelling = client.post(f"/api/games/{game_id}/cancel")
        assert cancelling.status_code == 204
        # 已发出的工具调用要等这一工具步骤完成，不能把工具结果丢掉。
        time.sleep(0.2)
        assert client.get(f"/api/games/{game_id}").json()["running"] is True
        assert not any(
            event["type"] == "run.cancelled" for event in read_events(tmp_path, game_id)
        )

        gate.set()
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert events[-1]["type"] == "run.cancelled"
        assert events[-1]["runId"] == run_id
        assert not any(event["type"] == "run.finished" for event in events)
        tool_finished = [event for event in events if event["type"] == "tool.finished"]
        assert len(tool_finished) == 1
        assert tool_finished[0]["name"] == "slow_tool"
        assert tool_finished[0]["ok"] is True

        # 已完成的工具步骤与结果成对保留，下一轮模型不会再被调用。
        messages = read_messages(tmp_path, game_id)
        assert any(
            isinstance(message, AIMessage)
            and any(call["name"] == "slow_tool" for call in message.tool_calls)
            for message in messages
        )
        assert any(
            isinstance(message, ToolMessage)
            and message.tool_call_id == "call_slow"
            and "slow_done" in message.content
            for message in messages
        )
        assert len(models[0].seen) == 1

        # 停止后下一轮立即继续，并且上下文包含这轮已完成的工具步骤。
        send_message(client, game_id, "第二轮：继续")
        wait_until_idle(client, game_id)
        assert len(models) == 2
        next_run_input = models[1].seen[0]
        assert any(
            isinstance(message, ToolMessage) and message.tool_call_id == "call_slow"
            for message in next_run_input
        )
        assert [m.content for m in next_run_input if isinstance(m, HumanMessage)] == [
            "第一轮：做一个游戏",
            "第二轮：继续",
        ]


def test_run_fails_when_tool_calls_exceed_limit(
    make_client, password: str, tmp_path: Path
) -> None:
    responses = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "list_files",
                    "args": {},
                    "id": f"call_{index}",
                    "type": "tool_call",
                }
            ],
        )
        for index in range(110)
    ]
    models: list[Any] = []

    def factory() -> Any:
        if not models:
            model: Any = ScriptedChatModel(responses=responses)
        else:
            model = RecordingModel(responses=build_fake_responses())
        models.append(model)
        return model

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)
        run_id = send_message(client, game_id, "第一轮：疯狂调用工具")
        wait_until_idle(client, game_id, timeout=60)

        events = read_events(tmp_path, game_id)
        assert events[-1]["type"] == "run.failed"
        assert events[-1]["runId"] == run_id
        assert "100" in events[-1]["error"]
        assert not any(event["type"] == "run.finished" for event in events)
        assert client.get(f"/api/games/{game_id}").json()["running"] is False

        # 默认最多允许 100 次工具调用，消息状态里不留下未配对的 tool_calls。
        started = [event for event in events if event["type"] == "tool.started"]
        assert len(started) == 100
        messages = read_messages(tmp_path, game_id)
        tool_ids = {
            message.tool_call_id
            for message in messages
            if isinstance(message, ToolMessage)
        }
        assert len(tool_ids) == 100
        for message in messages:
            if isinstance(message, AIMessage):
                for call in message.tool_calls:
                    assert call["id"] in tool_ids

        # 失败后仍能继续发消息，下一轮模型看到失败前已完成的步骤。
        send_message(client, game_id, "第二轮：重新开始")
        wait_until_idle(client, game_id)
        assert len(models) == 2
        next_run_input = models[1].seen[0]
        assert [m.content for m in next_run_input if isinstance(m, HumanMessage)] == [
            "第一轮：疯狂调用工具",
            "第二轮：重新开始",
        ]
        assert sum(isinstance(m, ToolMessage) for m in next_run_input) == 100


def test_run_times_out_with_readable_failure(
    make_client, password: str, tmp_path: Path
) -> None:
    started = threading.Event()
    models: list[Any] = []

    def factory() -> Any:
        if not models:
            model: Any = SlowStreamingModel(responses=[], started=started)
        else:
            model = RecordingModel(responses=build_fake_responses())
        models.append(model)
        return model

    with make_client(model_factory=factory, run_timeout_seconds=0.5) as client:
        login(client, password)
        game_id = create_game(client)
        run_id = send_message(client, game_id, "第一轮：一直生成")
        assert started.wait(timeout=15), "模型调用没有开始"
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert events[-1]["type"] == "run.failed"
        assert events[-1]["runId"] == run_id
        assert "超时" in events[-1]["error"]
        assert "0.5" in events[-1]["error"]
        assert not any(event["type"] == "run.finished" for event in events)
        assert client.get(f"/api/games/{game_id}").json()["running"] is False

        messages = read_messages(tmp_path, game_id)
        assert [m.content for m in messages if isinstance(m, HumanMessage)] == [
            "第一轮：一直生成"
        ]
        assert not any(isinstance(m, AIMessage) for m in messages)

        # 超时失败后可以立刻继续，下一轮上下文保留失败那轮的用户消息。
        send_message(client, game_id, "第二轮：继续")
        wait_until_idle(client, game_id)
        assert len(models) == 2
        next_run_input = models[1].seen[0]
        assert [m.content for m in next_run_input if isinstance(m, HumanMessage)] == [
            "第一轮：一直生成",
            "第二轮：继续",
        ]


def test_tool_call_limit_follows_configured_max_tool_calls_per_run(
    password: str, tmp_path: Path
) -> None:
    responses = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "list_files",
                    "args": {},
                    "id": f"call_{index}",
                    "type": "tool_call",
                }
            ],
        )
        for index in range(10)
    ]
    settings = Settings.from_env(
        {
            "GAME_AGENT_DATA_DIR": str(tmp_path / "data"),
            "APP_PASSWORD": password,
            "LLM_MODE": "fake",
            "GAME_AGENT_MAX_TOOL_CALLS_PER_RUN": "3",
        }
    )

    def factory() -> Any:
        return ScriptedChatModel(responses=responses)

    with TestClient(create_app(settings, model_factory=factory)) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "配置为 3 次工具调用")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert events[-1]["type"] == "run.failed"
        assert events[-1]["error"] == "本轮工具调用超过 3 次上限，已停止。"
        started = [event for event in events if event["type"] == "tool.started"]
        assert len(started) == 3
        assert not any(event["type"] == "run.finished" for event in events)


def test_run_timeout_uses_configured_run_timeout_seconds(
    password: str, tmp_path: Path
) -> None:
    started = threading.Event()
    settings = Settings.from_env(
        {
            "GAME_AGENT_DATA_DIR": str(tmp_path / "data"),
            "APP_PASSWORD": password,
            "LLM_MODE": "fake",
            "GAME_AGENT_RUN_TIMEOUT_SECONDS": "1",
        }
    )

    def factory() -> Any:
        return SlowStreamingModel(responses=[], started=started)

    with TestClient(create_app(settings, model_factory=factory)) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "配置为 1 秒超时")
        assert started.wait(timeout=15), "模型调用没有开始"
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert events[-1]["type"] == "run.failed"
        assert events[-1]["error"] == "运行超时（超过 1 秒），本轮已停止。"
        assert not any(event["type"] == "run.finished" for event in events)


class FailingAfterResponsesModel(ScriptedChatModel):
    """先按脚本完成前面的步骤，到指定调用次数后抛模型错误。"""

    fail_after: Any = None

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.fail_after is not None and self.idx >= self.fail_after:
            raise RuntimeError("模型服务不可用")
        return super()._generate(
            messages, stop=stop, run_manager=run_manager, **kwargs
        )


def test_model_failure_preserves_completed_steps_written_game_and_preview(
    make_client, password: str, tmp_path: Path
) -> None:
    models: list[Any] = []
    html = "<!doctype html><html><body><h1>已写入的游戏</h1></body></html>"

    def factory() -> Any:
        if not models:
            model: Any = FailingAfterResponsesModel(
                responses=[
                    AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "write_file",
                                "args": {"path": "index.html", "content": html},
                                "id": "call_write",
                                "type": "tool_call",
                            }
                        ],
                    )
                ],
                fail_after=1,
            )
        else:
            model = RecordingModel(responses=build_fake_responses())
        models.append(model)
        return model

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)
        run_id = send_message(client, game_id, "第一轮：先写页面")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert events[-1]["type"] == "run.failed"
        assert events[-1]["runId"] == run_id
        assert "模型服务不可用" in events[-1]["error"]
        assert not any(event["type"] == "run.finished" for event in events)
        assert client.get(f"/api/games/{game_id}").json()["running"] is False

        # 已写入的文件保留，失败后仍可通过预览试玩。
        preview = client.get(f"/preview/{game_id}/")
        assert preview.status_code == 200
        assert "已写入的游戏" in preview.text

        # 已完成的助手/工具步骤成对保留，用户消息保留。
        messages = read_messages(tmp_path, game_id)
        assert [m.content for m in messages if isinstance(m, HumanMessage)] == [
            "第一轮：先写页面"
        ]
        assert any(
            isinstance(message, ToolMessage) and message.tool_call_id == "call_write"
            for message in messages
        )
        assert any(
            isinstance(message, AIMessage)
            and any(call["id"] == "call_write" for call in message.tool_calls)
            for message in messages
        )

        # 失败后用户可立即继续，下一轮带上下文。
        send_message(client, game_id, "第二轮：继续修改")
        wait_until_idle(client, game_id)
        assert len(models) == 2
        next_run_input = models[1].seen[0]
        assert [m.content for m in next_run_input if isinstance(m, HumanMessage)] == [
            "第一轮：先写页面",
            "第二轮：继续修改",
        ]
        assert any(
            isinstance(message, ToolMessage) and message.tool_call_id == "call_write"
            for message in next_run_input
        )


def test_deterministic_tool_exception_is_returned_to_model_without_retry(
    make_client, password: str, tmp_path: Path
) -> None:
    calls: list[int] = []
    models: list[Any] = []

    def tools_factory(game_dir: Path):
        tools, state = build_tools(game_dir)

        @tool
        def exploding_tool() -> str:
            """确定性失败：不依赖外部状态，重试也不会成功。"""
            calls.append(1)
            raise ValueError("参数不合法，不要重试")

        return [*tools, exploding_tool], state

    def factory() -> Any:
        model = RecordingModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "exploding_tool",
                            "args": {},
                            "id": "call_boom",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "write_file",
                            "args": {"path": "index.html", "content": MINIMAL_HTML},
                            "id": "call_write",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "finish",
                            "args": {"summary": "已接住工具错误并完成"},
                            "id": "call_finish",
                            "type": "tool_call",
                        }
                    ],
                ),
            ]
        )
        models.append(model)
        return model

    with make_client(model_factory=factory, tools_factory=tools_factory) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "测试工具异常")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        # 工具异常转成模型可读的错误结果，run 继续并最终正常完成。
        assert events[-1]["type"] == "run.finished"
        failed = [
            event
            for event in events
            if event["type"] == "tool.finished" and event["name"] == "exploding_tool"
        ]
        assert len(failed) == 1
        assert failed[0]["ok"] is False
        assert "参数不合法" in failed[0]["error"]

        # 确定性异常只执行一次，ToolRetryMiddleware 不会重试。
        assert len(calls) == 1
        tool_messages = [
            message
            for message in models[0].seen[1]
            if isinstance(message, ToolMessage)
            and message.tool_call_id == "call_boom"
        ]
        assert len(tool_messages) == 1
        assert tool_messages[0].status == "error"
        assert "参数不合法" in tool_messages[0].content

        # 完成后的游戏仍可通过预览访问。
        preview = client.get(f"/preview/{game_id}/index.html")
        assert preview.status_code == 200
        assert "工具中间件" in preview.text


def test_transient_tool_exception_retries_once_then_returns_readable_error(
    make_client, password: str, tmp_path: Path
) -> None:
    calls: list[int] = []
    models: list[Any] = []

    def tools_factory(game_dir: Path):
        tools, state = build_tools(game_dir)

        @tool
        def always_timeout_tool() -> str:
            """每次调用都抛瞬时超时。"""
            calls.append(1)
            raise TimeoutError("临时超时")

        return [*tools, always_timeout_tool], state

    def factory() -> Any:
        model = RecordingModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "always_timeout_tool",
                            "args": {},
                            "id": "call_timeout",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "write_file",
                            "args": {"path": "index.html", "content": MINIMAL_HTML},
                            "id": "call_write",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "finish",
                            "args": {"summary": "瞬时异常已有限重试并回报"},
                            "id": "call_finish",
                            "type": "tool_call",
                        }
                    ],
                ),
            ]
        )
        models.append(model)
        return model

    with make_client(model_factory=factory, tools_factory=tools_factory) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "测试瞬时工具异常")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert events[-1]["type"] == "run.finished"
        failed = [
            event
            for event in events
            if event["type"] == "tool.finished"
            and event["name"] == "always_timeout_tool"
        ]
        assert len(failed) == 1
        assert failed[0]["ok"] is False
        assert "临时超时" in failed[0]["error"]

        # 初始执行 + 一次重试，之后不再无限重试。
        assert len(calls) == 2
        tool_messages = [
            message
            for message in models[0].seen[1]
            if isinstance(message, ToolMessage)
            and message.tool_call_id == "call_timeout"
        ]
        assert len(tool_messages) == 1
        assert tool_messages[0].status == "error"
        assert "临时超时" in tool_messages[0].content


@pytest.mark.parametrize(
    "raw_path", ["index.html", "./index.html", "sub/../index.html"]
)
def test_file_changed_event_uses_normalized_relative_path(
    make_client, password: str, tmp_path: Path, raw_path: str
) -> None:
    models: list[Any] = []

    def factory() -> Any:
        model = RecordingModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "write_file",
                            "args": {"path": raw_path, "content": MINIMAL_HTML},
                            "id": "call_write",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "finish",
                            "args": {"summary": "已归一化路径"},
                            "id": "call_finish",
                            "type": "tool_call",
                        }
                    ],
                ),
            ]
        )
        models.append(model)
        return model

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, f"写一个 {raw_path}")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert events[-1]["type"] == "run.finished"
        changed = [event for event in events if event["type"] == "file.changed"]
        assert [event["path"] for event in changed] == ["index.html"]
        # 前端按精确的 index.html 路径判断是否有预览；归一化后预览可见。
        preview = client.get(f"/preview/{game_id}/index.html")
        assert preview.status_code == 200
        assert "工具中间件" in preview.text
