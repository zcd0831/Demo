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
from tests.helpers import (
    create_game,
    login,
    read_events,
    send_message,
    wait_for_event,
    wait_until_idle,
)

MINIMAL_HTML = (
    "<!doctype html><html><head><title>进度</title></head>"
    "<body><canvas></canvas></body></html>"
)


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
        started_before = int(time.time() * 1000)
        run_id = send_message(client, game_id, "做一个游戏")
        wait_until_idle(client, game_id)
        started_after = int(time.time() * 1000)

        events = read_events(tmp_path, game_id)
        assert [event["seq"] for event in events] == list(range(1, len(events) + 1))

        progress = [event for event in events if event["type"] == "tool.progress"]
        by_call = {event["callId"]: event for event in progress}
        assert set(by_call) == {"call_list", "call_write", "call_finish"}
        # 每条进度都带该调用首个参数分片的 epoch 毫秒时间，供刷新/重连还原耗时。
        assert all(
            isinstance(event["startedAt"], int)
            and started_before <= event["startedAt"] <= started_after
            for event in progress
        )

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
        # 同一调用的所有进度共用首个分片的开始时间，不随每条事件漂移。
        assert progress[1]["startedAt"] == progress[0]["startedAt"]
        assert any(
            event["type"] == "tool.started" and event["callId"] == "call_write"
            for event in events
        )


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


class LateNameToolModel(ScriptedChatModel):
    """首个响应先发调用标识、后补工具名；后续响应沿用脚本分块。"""

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        if self.idx > 0:
            async for item in ChunkedToolModel._astream(
                self, messages, stop=stop, run_manager=run_manager, **kwargs
            ):
                yield item
            return
        self.idx += 1
        full_args = json.dumps(
            {"path": "index.html", "content": MINIMAL_HTML}, ensure_ascii=False
        )
        split = len('{"path": "index.html", "content": "')
        # 首个分片只有调用标识和部分参数，没有工具名。
        yield chunk(args=full_args[:split], call_id="call_late", index=0)
        # 只带名称、参数不增长：立即补一条进度。
        yield chunk(name="write_file", index=0)
        # 参数补完仍落在节流窗口内：不再额外发事件。
        yield chunk(args=full_args[split:], index=0)


def test_tool_name_completion_emits_immediately_once_and_replays_with_continuous_seq(
    make_client: Any, password: str, tmp_path: Path
) -> None:
    def factory() -> LateNameToolModel:
        return LateNameToolModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "write_file",
                            "args": {"path": "index.html", "content": MINIMAL_HTML},
                            "id": "call_late",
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
        run_id = send_message(client, game_id, "写一个游戏")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert [event["seq"] for event in events] == list(range(1, len(events) + 1))

        progress = [
            event
            for event in events
            if event["type"] == "tool.progress" and event["callId"] == "call_late"
        ]
        # 首片立即出卡；名称补全立即补一条；窗口内参数增长不再发。
        assert len(progress) == 2
        first_args_chars = len('{"path": "index.html", "content": "')
        assert progress[0]["name"] == ""
        assert progress[0]["argsChars"] == first_args_chars
        assert progress[0]["path"] == "index.html"
        assert isinstance(progress[0]["startedAt"], int)
        assert progress[1]["name"] == "write_file"
        assert progress[1]["callId"] == progress[0]["callId"]
        assert progress[1]["runId"] == run_id
        assert progress[1]["argsChars"] == progress[0]["argsChars"]
        assert progress[1]["path"] == progress[0]["path"]
        assert progress[1]["startedAt"] == progress[0]["startedAt"]
        assert progress[1]["elapsedMs"] >= progress[0]["elapsedMs"]
        assert progress[1]["seq"] > progress[0]["seq"]

        # tool.started 的语义与载荷保持不变。
        started = next(
            event
            for event in events
            if event["type"] == "tool.started" and event["callId"] == "call_late"
        )
        assert set(started) == {"seq", "type", "runId", "callId", "name", "args"}
        assert started["name"] == "write_file"
        assert started["args"] == {"path": "index.html", "content": MINIMAL_HTML}
        assert started["seq"] > progress[1]["seq"]

        # 名称补全事件写入事件日志，并在 SSE 回放中按 seq 连续出现。
        stored = client.get(f"/api/games/{game_id}/events").json()["events"]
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
        replayed = [
            event
            for event in received
            if event["type"] == "tool.progress" and event["callId"] == "call_late"
        ]
        assert [event["name"] for event in replayed] == ["", "write_file"]


class NameWithGrowthModel(ScriptedChatModel):
    """同一分片同时带名称和参数增长，并混入首个分片即带名称的调用。"""

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        if self.idx > 0:
            async for item in ChunkedToolModel._astream(
                self, messages, stop=stop, run_manager=run_manager, **kwargs
            ):
                yield item
            return
        self.idx += 1
        # 首个分片已经带名称：只发这一条进度。
        yield chunk(name="list_files", args="{}", call_id="call_named", index=0)
        # 先发调用标识与部分参数，再在同一个分片里补名称和剩余参数。
        yield chunk(args="{", call_id="call_growth", index=1)
        yield chunk(name="list_files", args="}", index=1)


def test_name_completion_merges_with_arg_growth_and_named_first_chunk_does_not_re_emit(
    make_client: Any, password: str, tmp_path: Path
) -> None:
    part1 = "{"
    part2 = "}"

    def factory() -> NameWithGrowthModel:
        return NameWithGrowthModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "list_files",
                            "args": {},
                            "id": "call_named",
                            "type": "tool_call",
                        },
                        {
                            "name": "list_files",
                            "args": {},
                            "id": "call_growth",
                            "type": "tool_call",
                        },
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

        events = read_events(tmp_path, game_id)
        assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
        progress = [event for event in events if event["type"] == "tool.progress"]

        named = [event for event in progress if event["callId"] == "call_named"]
        assert len(named) == 1
        assert named[0]["name"] == "list_files"
        assert named[0]["argsChars"] == len("{}")

        growth = [event for event in progress if event["callId"] == "call_growth"]
        assert len(growth) == 2
        assert growth[0]["name"] == ""
        assert growth[0]["argsChars"] == len(part1)
        # 同一个分片补上名称与参数增长时只有一条事件，两个字段都更新。
        assert growth[1]["name"] == "list_files"
        assert growth[1]["argsChars"] == len(part1) + len(part2)
        assert growth[1]["startedAt"] == growth[0]["startedAt"]

        started = {
            event["callId"]: event
            for event in events
            if event["type"] == "tool.started"
        }
        for call_id in ("call_named", "call_growth"):
            assert set(started[call_id]) == {
                "seq",
                "type",
                "runId",
                "callId",
                "name",
                "args",
            }
        assert started["call_growth"]["args"] == {}


class RepeatedNameToolModel(ScriptedChatModel):
    """补全名称后继续收到同名/无名称的无参数增长分片，随后模型失败。"""

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        yield chunk(
            args='{"path": "index.html", "content": "a',
            call_id="call_repeat",
            index=0,
        )
        yield chunk(name="write_file", index=0)
        # 同名且参数不增长：不再发事件。
        yield chunk(name="write_file", index=0)
        # 没有名称且参数不增长：也不发事件。
        yield chunk(index=0)
        raise RuntimeError("模型服务不可用")


def test_repeated_or_empty_name_without_arg_growth_does_not_emit_progress_again(
    make_client: Any, password: str, tmp_path: Path
) -> None:
    def factory() -> RepeatedNameToolModel:
        return RepeatedNameToolModel(responses=[])

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "写一个游戏")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
        assert events[-1]["type"] == "run.failed"
        progress = [event for event in events if event["type"] == "tool.progress"]
        # 首片一条，名称首次补全一条；同名或空名称的无增长分片不再发。
        assert len(progress) == 2
        assert [event["name"] for event in progress] == ["", "write_file"]
        assert progress[0]["argsChars"] == progress[1]["argsChars"]
        assert not any(event["type"] == "tool.started" for event in events)
