"""工具参数生成期间的进度事件：HTTP/SSE API seam 行为测试。"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from app.agent import ScriptedChatModel
from tests.helpers import create_game, login, send_message, wait_until_idle

MINIMAL_HTML = (
    "<!doctype html><html><head><title>进度</title></head>"
    "<body><canvas></canvas></body></html>"
)


def read_events(tmp_path: Path, game_id: str) -> list[dict[str, Any]]:
    path = tmp_path / "data" / "games" / game_id / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def chunk(
    *,
    name: str | None = None,
    args: str = "",
    call_id: str | None = None,
    index: int = 0,
) -> ChatGenerationChunk:
    return ChatGenerationChunk(
        message=AIMessageChunk(
            content="",
            tool_call_chunks=[
                {
                    "name": name,
                    "args": args,
                    "id": call_id,
                    "index": index,
                    "type": "tool_call_chunk",
                }
            ],
        )
    )


class ChunkedToolModel(ScriptedChatModel):
    """按脚本响应把每个工具调用的完整参数作为单个 tool_call_chunk 发出。"""

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        message = self.responses[min(self.idx, len(self.responses) - 1)]
        self.idx += 1
        if message.content:
            yield ChatGenerationChunk(message=AIMessageChunk(content=message.content))
        for index, call in enumerate(message.tool_calls):
            yield chunk(
                name=call["name"],
                args=json.dumps(call["args"], ensure_ascii=False),
                call_id=call["id"],
                index=index,
            )


def test_tool_progress_events_expose_fields_for_every_tool_and_keep_tool_started_payload(
    make_client: Any, password: str, tmp_path: Path
) -> None:
    calls = [
        {"name": "list_files", "args": {}, "id": "call_list", "type": "tool_call"},
        {
            "name": "write_file",
            "args": {"path": "index.html", "content": MINIMAL_HTML},
            "id": "call_write",
            "type": "tool_call",
        },
    ]

    def factory() -> ChunkedToolModel:
        return ChunkedToolModel(
            responses=[
                AIMessage(content="", tool_calls=calls),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "finish",
                            "args": {"summary": "完成了。"},
                            "id": "call_finish",
                            "type": "tool_call",
                        }
                    ],
                ),
            ]
        )

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)
        run_id = send_message(client, game_id, "做一个游戏")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert [event["seq"] for event in events] == list(range(1, len(events) + 1))

        progress = [event for event in events if event["type"] == "tool.progress"]
        by_call = {event["callId"]: event for event in progress}
        assert set(by_call) == {"call_list", "call_write", "call_finish"}

        list_progress = by_call["call_list"]
        assert list_progress["runId"] == run_id
        assert list_progress["name"] == "list_files"
        assert list_progress["argsChars"] == len("{}")
        assert list_progress["elapsedMs"] >= 0
        assert "path" not in list_progress

        write_progress = by_call["call_write"]
        assert write_progress["runId"] == run_id
        assert write_progress["name"] == "write_file"
        assert write_progress["argsChars"] == len(
            json.dumps(calls[1]["args"], ensure_ascii=False)
        )
        assert write_progress["path"] == "index.html"
        assert write_progress["elapsedMs"] >= 0

        started = {
            event["callId"]: event
            for event in events
            if event["type"] == "tool.started"
        }
        assert set(started) >= {"call_list", "call_write", "call_finish"}
        # tool.started 的语义与载荷保持不变：参数完整时才有，且仍带完整参数。
        assert set(started["call_write"]) == {
            "seq",
            "type",
            "runId",
            "callId",
            "name",
            "args",
        }
        assert started["call_write"]["args"] == calls[1]["args"]
        for call_id in ("call_list", "call_write", "call_finish"):
            assert by_call[call_id]["seq"] < started[call_id]["seq"]
        assert events[-1]["type"] == "run.finished"


class TimedToolChunkModel(ChunkedToolModel):
    """首个响应把 write_file 参数分片慢慢发出；后续响应走普通脚本分块。"""

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        if self.idx > 0:
            async for item in ChunkedToolModel._astream(
                self, messages, stop=stop, run_manager=run_manager, **kwargs
            ):
                yield item
            return
        self.idx += 1
        first_args = '{"path": "index.html", "content": "' + "a" * 8
        yield chunk(name="write_file", args=first_args, call_id="call_write", index=0)
        # 参数在增长，但都落在 500ms 节流窗口内：只累积，不发事件。
        for piece in ("b" * 8, "c" * 8):
            await asyncio.sleep(0.05)
            yield chunk(args=piece, index=0)
        # 窗口过去后参数继续增长：发第二条。
        await asyncio.sleep(0.6)
        yield chunk(args="d" * 8, index=0)
        # 紧接着的增长仍在窗口内：不发。
        await asyncio.sleep(0.05)
        yield chunk(args="e" * 8 + '"}', index=0)
        # 参数不再增长：即使等待超过 500ms 也不发心跳。
        await asyncio.sleep(0.6)
        yield chunk(args="", index=0)


def test_tool_progress_throttles_to_first_chunk_then_500ms_only_on_arg_growth(
    make_client: Any, password: str, tmp_path: Path
) -> None:
    first_args = '{"path": "index.html", "content": "' + "a" * 8

    def factory() -> TimedToolChunkModel:
        return TimedToolChunkModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "write_file",
                            "args": {"path": "index.html", "content": "abcdefgh"},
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
                            "args": {"summary": "完成了。"},
                            "id": "call_finish",
                            "type": "tool_call",
                        }
                    ],
                ),
            ]
        )

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "做一个游戏")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        progress = [
            event
            for event in events
            if event["type"] == "tool.progress" and event["callId"] == "call_write"
        ]
        # 首片立即发；节流窗口内的增长不发；窗口后发一条；无增长时不发心跳。
        assert len(progress) == 2
        assert progress[0]["argsChars"] == len(first_args)
        assert progress[0]["path"] == "index.html"
        expected_second = len(first_args) + len("b" * 8) + len("c" * 8) + len("d" * 8)
        assert progress[1]["argsChars"] == expected_second
        assert progress[1]["path"] == "index.html"
        assert progress[1]["elapsedMs"] - progress[0]["elapsedMs"] >= 500
        assert any(
            event["type"] == "tool.started" and event["callId"] == "call_write"
            for event in events
        )


def wait_for_event(
    tmp_path: Path,
    game_id: str,
    predicate: Any,
    timeout: float = 15,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    path = tmp_path / "data" / "games" / game_id / "events.jsonl"
    while time.monotonic() < deadline:
        if path.is_file():
            for event in read_events(tmp_path, game_id):
                if predicate(event):
                    return event
        time.sleep(0.02)
    raise AssertionError(f"游戏 {game_id} 等待事件超时")


class HangingProgressModel(ScriptedChatModel):
    """发出首个参数分片后挂起，模拟模型正在生成大段工具参数。"""

    started: Any = None

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        if self.started is not None:
            self.started.set()
        yield chunk(
            name="write_file",
            args='{"path": "index.html", "content": "半成品',
            call_id="call_write",
            index=0,
        )
        await asyncio.sleep(30)


def test_cancel_during_tool_arg_generation_keeps_progress_without_executing_tool(
    make_client: Any, password: str, tmp_path: Path
) -> None:
    started = threading.Event()

    def factory() -> HangingProgressModel:
        return HangingProgressModel(responses=[], started=started)

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)
        run_id = send_message(client, game_id, "写一个游戏")
        assert started.wait(timeout=15), "模型流式调用没有开始"
        wait_for_event(
            tmp_path,
            game_id,
            lambda event: event["type"] == "tool.progress"
            and event["callId"] == "call_write",
        )

        cancelling = client.post(f"/api/games/{game_id}/cancel")
        assert cancelling.status_code == 204
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert events[-1]["type"] == "run.cancelled"
        assert events[-1]["runId"] == run_id
        progress = [event for event in events if event["type"] == "tool.progress"]
        assert any(event["callId"] == "call_write" for event in progress)
        # 参数没生成完：不执行工具、不发 tool.started、不改文件。
        assert not any(event["type"] == "tool.started" for event in events)
        assert not any(event["type"] == "file.changed" for event in events)
        assert not (tmp_path / "data" / "games" / game_id / "index.html").exists()


class FailingProgressModel(ScriptedChatModel):
    """发出首个参数分片后抛出模型错误。"""

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        yield chunk(
            name="write_file",
            args='{"path": "index.html", "content": "半成品',
            call_id="call_write",
            index=0,
        )
        raise RuntimeError("模型服务不可用")


def test_model_failure_during_tool_arg_generation_keeps_progress_without_tool_start(
    make_client: Any, password: str, tmp_path: Path
) -> None:
    def factory() -> FailingProgressModel:
        return FailingProgressModel(responses=[])

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)
        run_id = send_message(client, game_id, "写一个游戏")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert events[-1]["type"] == "run.failed"
        assert events[-1]["runId"] == run_id
        progress = [event for event in events if event["type"] == "tool.progress"]
        assert any(event["callId"] == "call_write" for event in progress)
        assert not any(event["type"] == "tool.started" for event in events)
        assert not any(event["type"] == "file.changed" for event in events)
        assert not (tmp_path / "data" / "games" / game_id / "index.html").exists()


def test_timeout_during_tool_arg_generation_keeps_progress_without_tool_start(
    make_client: Any, password: str, tmp_path: Path
) -> None:
    started = threading.Event()

    def factory() -> HangingProgressModel:
        return HangingProgressModel(responses=[], started=started)

    with make_client(model_factory=factory, run_timeout_seconds=0.5) as client:
        login(client, password)
        game_id = create_game(client)
        run_id = send_message(client, game_id, "写一个游戏")
        assert started.wait(timeout=15), "模型流式调用没有开始"
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert events[-1]["type"] == "run.failed"
        assert events[-1]["runId"] == run_id
        assert "超时" in events[-1]["error"]
        progress = [event for event in events if event["type"] == "tool.progress"]
        assert any(event["callId"] == "call_write" for event in progress)
        assert not any(event["type"] == "tool.started" for event in events)
        assert not any(event["type"] == "file.changed" for event in events)


def test_tool_progress_events_replay_over_sse_after_reconnect(
    make_client: Any, password: str, tmp_path: Path
) -> None:
    def factory() -> ChunkedToolModel:
        return ChunkedToolModel(
            responses=[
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
                            "args": {"summary": "完成了。"},
                            "id": "call_finish",
                            "type": "tool_call",
                        }
                    ],
                ),
            ]
        )

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "写一个游戏")
        wait_until_idle(client, game_id)

        stored = client.get(f"/api/games/{game_id}/events").json()["events"]
        progress = [event for event in stored if event["type"] == "tool.progress"]
        assert {event["callId"] for event in progress} == {
            "call_write",
            "call_finish",
        }
        last_event_id = stored[0]["seq"]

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

        assert received == [event for event in stored if event["seq"] > last_event_id]
        assert event_ids == [event["seq"] for event in received]
        assert any(event["type"] == "tool.progress" for event in received)
