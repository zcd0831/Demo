"""Agent 的模型接入点、系统提示与游戏文件工具。

模型接入点只有一个：``model_factory()`` 每次 run 返回一个聊天模型。
``LLM_MODE=fake`` 使用脚本化假模型（不访问网络）；测试可以在
``create_app(..., model_factory=...)`` 注入按场景脚本化的假模型。
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Callable
from pathlib import Path

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from pydantic import Field

from .config import ConfigError, Settings

MessageFactory = Callable[[], BaseChatModel]

# 每个游戏的数据目录里只允许 Agent 操作游戏文件；这些文件由后端管理。
INTERNAL_FILES = frozenset({"meta.json", "messages.json", "events.jsonl"})
MAX_READ_CHARS = 30_000
SAMPLE_GAME_PATH = Path(__file__).with_name("sample_game.html")

SYSTEM_PROMPT = """你是「小游戏工坊」的网页小游戏制作助手，用中文和用户交流。

工作方式：
1. 先用 list_files 和 read_file 了解游戏目录当前有哪些文件，再决定怎么改；修改已有游戏时不要凭空覆盖。
2. 用 write_file 写出完整的游戏文件，入口固定为 index.html，其他文件用相对路径引用。
3. 只写 HTML / JS / CSS 文本文件，不要写入 meta.json、messages.json、events.jsonl 等内部文件。
4. 游戏必须可以直接试玩：有开始、结束和重新开始，支持键盘操作，也支持触屏，画面自适应视口。
5. 游戏状态只保存在内存里；禁止使用 localStorage、sessionStorage、cookie、fetch、WebSocket，也不要引用任何外部网络资源或 CDN。
6. 一轮结束时调用 finish(summary)，summary 用一两句中文说明这一轮做了什么。"""


# 摘要中间件用默认摘要提示词单独调用一次模型；假模型据此识别摘要请求，
# 避免消耗主脚本的响应序列。
SUMMARY_PROMPT_MARKER = "Context Extraction Assistant"
DEFAULT_SUMMARY_TEXT = "之前的对话摘要：保留了用户的核心需求与已经完成的修改。"


def is_summarization_request(messages) -> bool:
    """判断一次模型调用是不是摘要中间件发出的单条摘要提示词请求。"""
    if len(messages) != 1:
        return False
    message = messages[0]
    return (
        isinstance(message, HumanMessage)
        and isinstance(message.content, str)
        and SUMMARY_PROMPT_MARKER in message.content
    )


class ScriptedChatModel(BaseChatModel):
    """按固定顺序返回 AIMessage 的假模型；支持工具调用，不访问网络。"""

    responses: list[AIMessage]
    # 摘要中间件复用同一个模型时，用这几条响应生成摘要，不消耗主脚本。
    summary_responses: list[AIMessage] = Field(default_factory=list)
    idx: int = 0
    summary_idx: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, *, tool_choice=None, **kwargs):  # type: ignore[override]
        # 假模型按脚本生成 tool_calls，不真正绑定工具 schema。
        return self

    def _generate(
        self,
        messages,
        stop=None,
        run_manager=None,
        **kwargs,
    ) -> ChatResult:
        if is_summarization_request(messages):
            if self.summary_responses:
                message = self.summary_responses[
                    min(self.summary_idx, len(self.summary_responses) - 1)
                ]
                self.summary_idx += 1
            else:
                message = AIMessage(content=DEFAULT_SUMMARY_TEXT)
            return ChatResult(generations=[ChatGeneration(message=message)])
        message = self.responses[min(self.idx, len(self.responses) - 1)]
        self.idx += 1
        return ChatResult(generations=[ChatGeneration(message=message)])


def build_fake_responses() -> list[AIMessage]:
    """固定顺序调用 list_files / write_file / read_file / finish 的脚本。"""
    nonce = secrets.token_hex(4)
    sample_html = SAMPLE_GAME_PATH.read_text(encoding="utf-8")
    summary = (
        "已创建 index.html：一个可直接试玩的「接星星」小游戏。"
        "支持方向键 / A D 和触屏拖动，包含开始、倒计时与再来一局。"
    )
    return [
        AIMessage(
            content="我先看看这个游戏目录里现在有哪些文件。",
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
            content="现在写入完整的 index.html，做成一个可以直接试玩的接星星小游戏。",
            tool_calls=[
                {
                    "name": "write_file",
                    "args": {"path": "index.html", "content": sample_html},
                    "id": f"call_write_{nonce}",
                    "type": "tool_call",
                }
            ],
        ),
        AIMessage(
            content="文件写好了，我读回来确认内容完整、没有截断。",
            tool_calls=[
                {
                    "name": "read_file",
                    "args": {"path": "index.html", "offset": 0, "limit": MAX_READ_CHARS},
                    "id": f"call_read_{nonce}",
                    "type": "tool_call",
                }
            ],
        ),
        AIMessage(
            content="游戏已经生成完成，可以开始试玩了。",
            tool_calls=[
                {
                    "name": "finish",
                    "args": {"summary": summary},
                    "id": f"call_finish_{nonce}",
                    "type": "tool_call",
                }
            ],
        ),
    ]


def build_fake_model() -> ScriptedChatModel:
    return ScriptedChatModel(responses=build_fake_responses())


def build_model_factory(settings: Settings) -> MessageFactory:
    """按配置返回模型工厂；真实模型接入点保留给后续 ticket。"""
    if settings.llm_mode == "fake":
        return build_fake_model
    if settings.llm_mode == "openai":
        raise ConfigError(
            "当前版本尚未实现 LLM_MODE=openai；请设置 LLM_MODE=fake 使用脚本化假模型。"
        )
    raise ConfigError(f"不支持的 LLM_MODE：{settings.llm_mode!r}。")


def build_tools(game_dir: Path) -> tuple[list, dict[str, str | None]]:
    """构造绑定到某个游戏目录的工具，并返回供 run 收集 finish 小结的状态。"""
    game_dir = game_dir.resolve()
    state: dict[str, str | None] = {"finish_summary": None}

    def resolve_path(raw_path: str) -> tuple[Path, str]:
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError("路径不能为空。")
        if "\x00" in raw_path:
            raise ValueError("路径不能包含空字符。")
        candidate = Path(raw_path)
        if candidate.is_absolute():
            raise ValueError(f"路径必须是游戏目录内的相对路径：{raw_path}")
        resolved = (game_dir / candidate).resolve()
        if resolved != game_dir and not resolved.is_relative_to(game_dir):
            raise ValueError(f"路径越出游戏目录：{raw_path}")
        relative = resolved.relative_to(game_dir).as_posix()
        if relative in INTERNAL_FILES:
            raise ValueError(f"不能读写内部文件：{relative}")
        return resolved, relative

    @tool
    def list_files() -> str:
        """列出当前游戏目录里可操作的 HTML/JS/CSS 文件（相对路径）。"""
        files: list[str] = []
        for path in sorted(game_dir.rglob("*")):
            if not path.is_file():
                continue
            resolved = path.resolve()
            if not resolved.is_relative_to(game_dir):
                continue
            relative = resolved.relative_to(game_dir).as_posix()
            if relative in INTERNAL_FILES:
                continue
            files.append(relative)
        return "\n".join(files) if files else "（目录为空）"

    @tool
    def read_file(path: str, offset: int = 0, limit: int = MAX_READ_CHARS) -> str:
        """读取游戏目录内的文本文件；offset 为起始字符，单次最多返回 30000 字符。"""
        try:
            target, relative = resolve_path(path)
        except ValueError as exc:
            return f"错误：{exc}"
        if not target.is_file():
            return f"错误：文件不存在：{relative}"
        try:
            content = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return f"错误：无法读取 {relative}：{exc}"
        start = max(0, int(offset))
        count = max(1, min(int(limit), MAX_READ_CHARS))
        chunk = content[start : start + count]
        if start >= len(content):
            return "（已读到文件末尾）"
        return chunk

    @tool
    def write_file(path: str, content: str) -> str:
        """把文本内容原子写入游戏目录内的文件；路径必须位于游戏目录内。"""
        try:
            target, relative = resolve_path(path)
        except ValueError as exc:
            return f"错误：{exc}"
        if target == game_dir or target.is_dir():
            return f"错误：路径不是文件：{relative}"
        data = content.encode("utf-8")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            temp_path = target.with_name(f".{target.name}.{secrets.token_hex(4)}.tmp")
            try:
                temp_path.write_bytes(data)
                os.replace(temp_path, target)
            finally:
                temp_path.unlink(missing_ok=True)
        except OSError as exc:
            return f"错误：写入 {relative} 失败：{exc}"
        return f"已写入 {relative}（{len(data)} 字节）"

    @tool
    def finish(summary: str) -> str:
        """结束本轮生成；summary 用一两句中文说明这一轮做了什么。"""
        cleaned = summary.strip() if isinstance(summary, str) else ""
        if not cleaned:
            return "错误：finish 需要提供一两句中文说明。"
        state["finish_summary"] = cleaned
        return f"已结束本轮：{cleaned}"

    return [list_files, read_file, write_file, finish], state
