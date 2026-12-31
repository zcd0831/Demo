"""真实模型接线：思考内容事件与模型错误映射（不访问外部模型/网络 API）。

模型工厂字段与配置必填项属于进程级启动行为，统一由
``test_startup_config.py`` 通过 ``python -m app --check`` 覆盖；这里只保留
HTTP/SSE API 行为断言，模型通过可注入的脚本化假模型接入。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from app.agent import ScriptedChatModel, build_fake_responses

TEST_PASSWORD = "test-password-2f8c"
DEFAULT_MESSAGE = "做一个接星星的小游戏"


def login(client: TestClient) -> None:
    response = client.post("/api/auth/login", json={"password": TEST_PASSWORD})
    assert response.status_code == 204


def create_game(client: TestClient) -> str:
    response = client.post("/api/games")
    assert response.status_code == 201
    return response.json()["id"]


def send_message(client: TestClient, game_id: str, content: str) -> str:
    response = client.post(f"/api/games/{game_id}/messages", json={"content": content})
    assert response.status_code == 200, response.text
    return response.json()["runId"]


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


class ReasoningStreamModel(ScriptedChatModel):
    """把脚本响应按块流式发出，在旁白前用两个 best-effort 字段给出思考内容。"""

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        message = self.responses[min(self.idx, len(self.responses) - 1)]
        self.idx += 1
        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content="",
                additional_kwargs={"reasoning_content": "先想清楚玩法，"},
            )
        )
        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content="",
                response_metadata={"reasoning": "再确认文件结构。"},
            )
        )
        if message.content:
            yield ChatGenerationChunk(message=AIMessageChunk(content=message.content))
        for index, call in enumerate(message.tool_calls):
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": call["name"],
                            "args": json.dumps(call["args"], ensure_ascii=False),
                            "id": call["id"],
                            "index": index,
                            "type": "tool_call_chunk",
                        }
                    ],
                )
            )


def test_model_reasoning_chunks_become_reasoning_delta_events(
    make_client: Any, tmp_path: Path
) -> None:
    def factory() -> ReasoningStreamModel:
        return ReasoningStreamModel(responses=build_fake_responses())

    with make_client(model_factory=factory) as client:
        login(client)
        game_id = create_game(client)
        run_id = send_message(client, game_id, DEFAULT_MESSAGE)
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert events[0]["type"] == "run.started"
        assert events[-1]["type"] == "run.finished"
        assert events[-1]["summary"]
        assert [event["seq"] for event in events] == list(
            range(1, len(events) + 1)
        )

        reasoning = [
            event for event in events if event["type"] == "reasoning.delta"
        ]
        narration = [event for event in events if event["type"] == "assistant.delta"]
        assert reasoning, "思考内容应产生 reasoning.delta 事件"
        assert [event["text"] for event in reasoning[:2]] == [
            "先想清楚玩法，",
            "再确认文件结构。",
        ]
        assert all(event["runId"] == run_id for event in reasoning)
        assert narration
        # 思考内容不会被当成旁白。
        narration_text = "".join(event["text"] for event in narration)
        assert "先想清楚玩法" not in narration_text
        assert "再确认文件结构" not in narration_text
        # 每一步的思考先于同一步的旁白出现。
        assert reasoning[0]["seq"] < narration[0]["seq"]


class FailingModel(ScriptedChatModel):
    error: Any = None

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        raise self.error


def _http_error(cls: Any, status: int, message: str) -> Exception:
    request = httpx.Request("POST", "https://llm.example.invalid/v1/chat/completions")
    response = httpx.Response(status, request=request)
    return cls(message, response=response, body=None)


def _timeout_error() -> Exception:
    request = httpx.Request("POST", "https://llm.example.invalid/v1/chat/completions")
    return openai.APITimeoutError(request=request)


@pytest.mark.parametrize(
    ("error_factory", "expected", "forbidden"),
    [
        (
            lambda: _http_error(
                openai.AuthenticationError,
                401,
                "Incorrect API key provided: sk-test-secret",
            ),
            "鉴权",
            "sk-test-secret",
        ),
        (
            lambda: _http_error(openai.RateLimitError, 429, "Rate limit reached"),
            "限流",
            "",
        ),
        (_timeout_error, "超时", ""),
    ],
)
def test_model_errors_become_readable_run_failed(
    make_client: Any,
    tmp_path: Path,
    error_factory: Any,
    expected: str,
    forbidden: str,
) -> None:
    def factory() -> FailingModel:
        return FailingModel(responses=[], error=error_factory())

    with make_client(model_factory=factory) as client:
        login(client)
        game_id = create_game(client)
        run_id = send_message(client, game_id, DEFAULT_MESSAGE)
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert events[-1]["type"] == "run.failed"
        assert events[-1]["runId"] == run_id
        assert not any(event["type"] == "run.finished" for event in events)
        assert expected in events[-1]["error"]
        if forbidden:
            assert forbidden not in events[-1]["error"]
        assert client.get(f"/api/games/{game_id}").json()["running"] is False
