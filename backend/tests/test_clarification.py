"""系统提示里的需求澄清工作流程：在模型调用边界记录并断言系统提示。

澄清只是系统提示里的软约束，没有新增工具、API 或硬门禁；测试通过
``create_app(..., model_factory=...)`` 注入记录模型，观察模型实际收到的消息。
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage, SystemMessage
from pydantic import Field

from app.agent import ScriptedChatModel
from tests.helpers import create_game, login, send_message, wait_until_idle


class RecordingModel(ScriptedChatModel):
    """记录每次模型调用收到的完整消息列表，包含系统提示。"""

    seen: list[list[Any]] = Field(default_factory=list)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


def system_prompt_from_first_call(models: list[RecordingModel]) -> str:
    assert models, "模型没有被调用"
    messages = models[0].seen[0]
    system_messages = [m for m in messages if isinstance(m, SystemMessage)]
    assert len(system_messages) == 1, "模型输入里应当有且只有一条系统提示"
    content = system_messages[0].content
    assert isinstance(content, str)
    return content


def test_system_prompt_requires_clarifying_new_game_before_writing(
    make_client, password: str
) -> None:
    models: list[RecordingModel] = []

    def factory() -> RecordingModel:
        model = RecordingModel(responses=[AIMessage(content="好的，我先和你确认几个问题。")])
        models.append(model)
        return model

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "我想做一个游戏")
        wait_until_idle(client, game_id)

    prompt = system_prompt_from_first_call(models)
    # 这些精确短语断言是有意的系统提示回归保护，不是对实现细节的耦合。
    assert "澄清" in prompt
    assert "新游戏" in prompt
    assert "不够明确" in prompt
    assert "复述" in prompt
    assert "2–4 个关键问题" in prompt
    assert "推荐默认值" in prompt
    assert "不要写任何文件" in prompt
    assert "用户回复后" in prompt
    assert "就按默认做" in prompt


def test_system_prompt_allows_skipping_clarification_and_limits_existing_game_questions(
    make_client, password: str
) -> None:
    models: list[RecordingModel] = []

    def factory() -> RecordingModel:
        model = RecordingModel(responses=[AIMessage(content="好的，我直接开始做。")])
        models.append(model)
        return model

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "直接做一个接星星游戏")
        wait_until_idle(client, game_id)

    prompt = system_prompt_from_first_call(models)
    # 这些精确短语断言是有意的系统提示回归保护，不是对实现细节的耦合。
    assert "足够具体" in prompt
    assert "直接做" in prompt
    assert "修改已有游戏" in prompt
    assert "歧义" in prompt
    assert "软约束" in prompt
    assert "不是硬性拦截" in prompt
    assert "根据需求明确程度判断" in prompt


def test_system_prompt_only_requires_validation_after_file_changes(
    make_client, password: str
) -> None:
    models: list[RecordingModel] = []

    def factory() -> RecordingModel:
        model = RecordingModel(responses=[AIMessage(content="好的，我先和你聊聊需求。")])
        models.append(model)
        return model

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "我想做一个游戏")
        wait_until_idle(client, game_id)

    prompt = system_prompt_from_first_call(models)
    # 这些精确短语断言是有意的系统提示回归保护，不是对实现细节的耦合。
    assert "只有本轮成功改动了游戏文件" in prompt
    assert "没有改动游戏文件" in prompt
    assert "不需要调用 validate()" in prompt
    assert "finish 会跳过校验" in prompt
    assert "自然结束" in prompt
