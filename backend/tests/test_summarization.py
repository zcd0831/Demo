"""长对话上下文摘要：通过 HTTP API 与脚本化假模型构造超过阈值的历史。"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, messages_from_dict
from pydantic import Field

from app.agent import ScriptedChatModel
from app.main import create_app
from app.config import Settings

TEST_PASSWORD = "test-password-2f8c"
LONG_MESSAGE = "请记住这些要求：" + "要做一个接星星的小游戏。" * 1250
BIG_FILE_CONTENT = "x" * 7000
SUMMARY_TEXT = "摘要标记：用户要做一个接星星的网页小游戏，已经完成了文件查看。"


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
    return response.json()["runId"]


def wait_until_idle(client: TestClient, game_id: str, timeout: float = 30) -> None:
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


def is_summary_request(messages: list) -> bool:
    """摘要调用只包含一条摘要提示词，与主对话的多条消息区分开。"""
    if len(messages) != 1:
        return False
    message = messages[0]
    return (
        isinstance(message, HumanMessage)
        and isinstance(message.content, str)
        and "Context Extraction Assistant" in message.content
    )


class RecordingModel(ScriptedChatModel):
    seen: list[list[Any]] = Field(default_factory=list)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if not is_summary_request(list(messages)):
            self.seen.append(list(messages))
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


def long_context_script(nonce: str) -> list[AIMessage]:
    """10 次工具调用（写一次、读九次大文件）让旧消息总量超过 20k token。"""
    steps = [
        AIMessage(
            content="先把游戏文件写出来。",
            tool_calls=[
                {
                    "name": "write_file",
                    "args": {"path": "index.html", "content": BIG_FILE_CONTENT},
                    "id": f"call_write_{nonce}",
                    "type": "tool_call",
                }
            ],
        )
    ]
    for index in range(9):
        steps.append(
            AIMessage(
                content="再读一遍确认内容。",
                tool_calls=[
                    {
                        "name": "read_file",
                        "args": {"path": "index.html", "offset": 0, "limit": 7000},
                        "id": f"call_read_{nonce}_{index}",
                        "type": "tool_call",
                    }
                ],
            )
        )
    steps.append(
        AIMessage(
            content="这一轮先到这里。",
            tool_calls=[
                {
                    "name": "finish",
                    "args": {"summary": "写好并确认了文件，这一轮结束。"},
                    "id": f"call_finish_{nonce}",
                    "type": "tool_call",
                }
            ],
        )
    )
    return steps


def short_script(nonce: str) -> list[AIMessage]:
    return [
        AIMessage(
            content="我先看一下目录里的文件。",
            tool_calls=[
                {
                    "name": "list_files",
                    "args": {},
                    "id": f"call_list_{nonce}",
                    "type": "tool_call",
                }
            ],
        ),
        AIMessage(
            content="这一轮先到这里。",
            tool_calls=[
                {
                    "name": "finish",
                    "args": {"summary": "查看完文件列表，这一轮结束。"},
                    "id": f"call_finish_{nonce}",
                    "type": "tool_call",
                }
            ],
        ),
    ]


def many_messages_script(nonce: str) -> list[AIMessage]:
    """10 次 list_files 让消息数超过 20，而保留的近期消息本身很小。"""
    steps: list[AIMessage] = []
    for index in range(10):
        steps.append(
            AIMessage(
                content="我再确认一下目录里的文件。",
                tool_calls=[
                    {
                        "name": "list_files",
                        "args": {},
                        "id": f"call_list_{nonce}_{index}",
                        "type": "tool_call",
                    }
                ],
            )
        )
    steps.append(
        AIMessage(
            content="这一轮先到这里。",
            tool_calls=[
                {
                    "name": "finish",
                    "args": {"summary": "查看完文件列表，这一轮结束。"},
                    "id": f"call_finish_{nonce}",
                    "type": "tool_call",
                }
            ],
        )
    )
    return steps


def run_conversation(
    tmp_path: Path,
    script: list[AIMessage],
    *,
    context_window_tokens: int | None = None,
    profile: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[RecordingModel]]:
    """用 HTTP/SSE 跑一轮对话，返回事件和注入的模型。"""
    models: list[RecordingModel] = []

    def factory() -> RecordingModel:
        model = RecordingModel(
            responses=script,
            summary_responses=[AIMessage(content=SUMMARY_TEXT)],
            profile=profile,
        )
        models.append(model)
        return model

    env = {
        "GAME_AGENT_DATA_DIR": str(tmp_path / "data"),
        "APP_PASSWORD": TEST_PASSWORD,
        "LLM_MODE": "fake",
    }
    if context_window_tokens is not None:
        env["GAME_AGENT_CONTEXT_WINDOW_TOKENS"] = str(context_window_tokens)

    with TestClient(
        create_app(Settings.from_env(env), model_factory=factory)
    ) as client:
        login(client, TEST_PASSWORD)
        game_id = create_game(client)
        send_message(client, game_id, LONG_MESSAGE)
        wait_until_idle(client, game_id)
        events = read_events(tmp_path, game_id)
    return events, models


def summarized_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [event for event in events if event["type"] == "context.summarized"]


def test_low_context_window_triggers_summarization(tmp_path: Path) -> None:
    # 4,000 token 窗口 → 0.8 倍阈值 3,200；对话约 4.1k token，保留的近期消息很小。
    events, _ = run_conversation(
        tmp_path, many_messages_script("low"), context_window_tokens=4_000
    )

    assert len(summarized_events(events)) == 1


def test_high_context_window_skips_summarization(tmp_path: Path) -> None:
    events, _ = run_conversation(
        tmp_path, many_messages_script("high"), context_window_tokens=100_000
    )

    assert summarized_events(events) == []


def test_model_profile_window_is_used_when_env_is_unset(tmp_path: Path) -> None:
    # 环境变量未设置时，使用模型 profile 的 max_input_tokens（4,000 → 3,200）。
    events, _ = run_conversation(
        tmp_path,
        many_messages_script("profile"),
        profile={"max_input_tokens": 4_000},
    )

    assert len(summarized_events(events)) == 1


def test_context_window_env_overrides_model_profile(tmp_path: Path) -> None:
    # profile 的 4,000 会触发摘要，但环境变量 100,000 优先，因此不触发。
    events, _ = run_conversation(
        tmp_path,
        many_messages_script("override"),
        context_window_tokens=100_000,
        profile={"max_input_tokens": 4_000},
    )

    assert summarized_events(events) == []


def test_unknown_profile_falls_back_to_128k_with_warning(
    tmp_path: Path, caplog: Any
) -> None:
    with caplog.at_level(logging.WARNING, logger="app.runs"):
        events, _ = run_conversation(tmp_path, long_context_script("fallback"))

    # 21k token 的对话低于 128,000 × 0.8 = 102,400，不应触发摘要。
    assert summarized_events(events) == []
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING and record.name == "app.runs"
    ]
    assert any(
        "GAME_AGENT_CONTEXT_WINDOW_TOKENS" in message and "128000" in message
        for message in warnings
    )
    # 回退提示只在服务端日志，不进入时间线事件。
    assert not any(
        "GAME_AGENT_CONTEXT_WINDOW_TOKENS" in json.dumps(event, ensure_ascii=False)
        or "128000" in json.dumps(event, ensure_ascii=False)
        for event in events
    )


def test_long_conversation_is_summarized_and_next_round_continues(
    tmp_path: Path,
) -> None:
    models: list[RecordingModel] = []
    # 第一轮：10 次工具调用让消息数超过 20，长用户消息在下一轮前被压缩。
    # 第二轮：只做两次调用，验证加载摘要后不会重复摘要。
    # 显式低窗口：25,000 × 0.8 = 20,000，保持这条测试原本依赖的摘要阈值。
    scripts = [long_context_script("first"), short_script("second")]

    def factory() -> RecordingModel:
        script = scripts[min(len(models), len(scripts) - 1)]
        model = RecordingModel(
            responses=script,
            summary_responses=[AIMessage(content=SUMMARY_TEXT)],
        )
        models.append(model)
        return model

    with TestClient(
        create_app(
            # 模型由测试工厂注入，这里显式用 fake 模式跳过 OpenAI 必填配置。
            Settings(
                data_dir=tmp_path / "data",
                app_password=TEST_PASSWORD,
                llm_mode="fake",
                context_window_tokens=25_000,
            ),
            model_factory=factory,
        )
    ) as client:
        login(client, TEST_PASSWORD)
        game_id = create_game(client)

        first_run = send_message(client, game_id, LONG_MESSAGE)
        wait_until_idle(client, game_id)

        first_events = read_events(tmp_path, game_id)
        summaries = [
            event for event in first_events if event["type"] == "context.summarized"
        ]
        assert len(summaries) == 1, [event["type"] for event in first_events]
        summarized = summaries[0]
        assert summarized["runId"] == first_run
        assert summarized["compressedMessages"] == 1
        assert isinstance(summarized["summaryLength"], int)
        assert summarized["summaryLength"] > 0

        first_messages = read_messages(tmp_path, game_id)
        summary_messages = [
            message
            for message in first_messages
            if isinstance(message, HumanMessage)
            and message.additional_kwargs.get("lc_source") == "summarization"
        ]
        assert len(summary_messages) == 1
        assert SUMMARY_TEXT in summary_messages[0].content
        # 摘要长度对应持久化的摘要消息正文长度。
        assert summarized["summaryLength"] == len(summary_messages[0].content)
        # 被压缩的长用户消息不再出现在消息状态里，摘要消息保留下来。
        assert LONG_MESSAGE not in [
            message.content
            for message in first_messages
            if isinstance(message, HumanMessage)
        ]

        second_run = send_message(client, game_id, "第二轮：给游戏加一个计时器")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        # events.jsonl 只追加不裁剪：第一轮的完整用户消息与事件仍在。
        assert events[0]["type"] == "run.started"
        assert events[0]["content"] == LONG_MESSAGE
        assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
        assert len(events) > len(first_events)
        # 本轮没有再次触发摘要。
        assert [event for event in events if event["type"] == "context.summarized"] == [
            summarized
        ]
        assert any(
            event["type"] == "run.started"
            and event["runId"] == second_run
            and event["content"] == "第二轮：给游戏加一个计时器"
            for event in events
        )

        # 下一轮第一次调用模型时带上了摘要消息，且记住了要点。
        assert len(models) == 2
        second_run_input = models[1].seen[0]
        second_summaries = [
            message
            for message in second_run_input
            if isinstance(message, HumanMessage)
            and message.additional_kwargs.get("lc_source") == "summarization"
        ]
        assert len(second_summaries) == 1
        assert SUMMARY_TEXT in second_summaries[0].content

        final_messages = read_messages(tmp_path, game_id)
        persisted_summaries = [
            message
            for message in final_messages
            if isinstance(message, HumanMessage)
            and message.additional_kwargs.get("lc_source") == "summarization"
        ]
        assert len(persisted_summaries) == 1
        assert any(
            isinstance(message, HumanMessage)
            and message.content == "第二轮：给游戏加一个计时器"
            for message in final_messages
        )
