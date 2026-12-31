"""Agent 的模型接入点、系统提示与游戏文件工具。

模型接入点只有一个：``model_factory()`` 每次 run 返回一个聊天模型。
默认 ``LLM_MODE=openai`` 通过 ``ChatOpenAI`` 调用 OpenAI 兼容接口；
``LLM_MODE=fake`` 使用脚本化假模型（不访问网络）；测试可以在
``create_app(..., model_factory=...)`` 注入按场景脚本化的假模型。
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import TypedDict

import openai
from langchain.agents.middleware import ToolErrorMiddleware, ToolRetryMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from pydantic import Field

from .config import (
    ConfigError,
    DEFAULT_CONTEXT_WINDOW_TOKENS,
    DEFAULT_MAX_READ_CHARS,
    Settings,
)
from .storage import atomic_write
from .validation import validate_game

logger = logging.getLogger(__name__)

MessageFactory = Callable[[], BaseChatModel]

# 每个游戏的数据目录里只允许 Agent 操作游戏文件；这些文件由后端管理。
INTERNAL_FILES = frozenset({"meta.json", "messages.json", "events.jsonl"})
# 游戏文件白名单：可位于子目录，但扩展名只允许这三种。
ALLOWED_EXTENSIONS = frozenset({".html", ".js", ".css"})
# 单个游戏所有游戏文件累计上限。
MAX_GAME_BYTES = 3 * 1024 * 1024
SAMPLE_GAME_PATH = Path(__file__).with_name("sample_game.html")
# 会修改游戏文件的工具：run 据其成功结果发出 file.changed 事件。
FILE_CHANGE_TOOLS = frozenset({"write_file", "edit_file", "delete_file"})
TOOL_ERROR_PREFIX = "错误："
# 本轮没有成功改动游戏文件时，自然结束的 run.finished 使用固定总结。
NO_CHANGE_SUMMARY = "本轮未改动游戏文件。"


class ToolState(TypedDict):
    """本轮工具执行期间收集的状态：finish 小结与是否成功改动过游戏文件。"""

    finish_summary: str | None
    file_changed: bool


def has_internal_segment(relative: str) -> bool:
    """相对路径的任意一段命中内部文件名即视为不可访问。"""
    return any(part.lower() in INTERNAL_FILES for part in Path(relative).parts)


SYSTEM_PROMPT = """你是「小游戏工坊」的网页小游戏制作助手，用中文和用户交流。

需求澄清：
- 新游戏：如果用户的第一条需求还不够明确，先不要写任何文件。用 1–2 句话复述你的理解，再提出 2–4 个关键问题，每个问题都给出推荐默认值，然后等用户回复；用户回复后再开始开发；用户回复“就按默认做”时，按推荐默认值直接开始开发。
- 如果用户的第一条需求已经足够具体，或者用户明确说“直接做”，就直接开始开发，不必为了澄清而停顿。
- 修改已有游戏：先了解现有实现；只有需求有歧义时才提问，没有歧义的日常修改直接做。
- 以上澄清流程只是软约束，不是硬性拦截：是否询问由你根据需求明确程度判断，你随时都可以按需要使用文件工具。

工作方式：
1. 先用 list_files 和 read_file 了解游戏目录当前有哪些文件，再决定怎么改；修改已有游戏时不要凭空覆盖。
2. 用 write_file 写出完整的游戏文件，入口固定为 index.html，其他文件用相对路径引用（可以放在 css/、js/ 这类子目录里）。index.html 必须包含 <!doctype html>、<html>、<head>、<body> 基本结构且不能为空。
3. 小改动优先用 edit_file(path, old_string, new_string, replace_all)，删除不再需要的文件用 delete_file(path)。
4. 只操作游戏目录内的 HTML / JS / CSS 文本文件；内部文件由系统管理，工具无法读写。单个游戏的所有游戏文件累计不能超过 3MB。
5. 游戏必须可以直接试玩：有开始、结束和重新开始，支持键盘操作，也支持触屏，画面自适应视口。
6. 游戏状态只保存在内存里；禁止使用 localStorage、sessionStorage、cookie、fetch、WebSocket，也不要引用任何外部网络资源或 CDN（HTML 属性、CSS 的 url()/@import、JS 的 import / 动态加载等都不能指向 http(s):// 或 // 地址）。
7. 只有本轮成功改动了游戏文件（write_file / edit_file / delete_file），结束前才必须先调用 validate() 做静态校验：它会检查 index.html、基本 HTML 结构、外部资源引用，并按 <script> 的 type 做 JavaScript 语法检查（module 用 .mjs，其余用 .cjs，经 node --check）。校验失败会返回可读错误，请按提示修复后再次 validate。
8. 一轮结束时调用 finish(summary)，summary 用一两句中文说明这一轮做了什么。若本轮成功改动了游戏文件，finish 内部会先执行 validate，校验不通过时本轮不会结束，而是把错误返回给你继续修复；只有校验通过才会结束本轮。若本轮没有改动游戏文件（例如只是在聊天或澄清需求），不需要调用 validate()，finish 会跳过校验；也可以不调用 finish，让本轮自然结束。"""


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
    """固定顺序调用 list_files / write_file / read_file / validate / finish 的脚本。"""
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
                    "args": {
                        "path": "index.html",
                        "offset": 0,
                        "limit": DEFAULT_MAX_READ_CHARS,
                    },
                    "id": f"call_read_{nonce}",
                    "type": "tool_call",
                }
            ],
        ),
        AIMessage(
            content="文件内容确认无误，现在调用 validate 做静态校验，确认入口、结构和脚本语法。",
            tool_calls=[
                {
                    "name": "validate",
                    "args": {},
                    "id": f"call_validate_{nonce}",
                    "type": "tool_call",
                }
            ],
        ),
        AIMessage(
            content="校验通过，游戏已经生成完成，可以开始试玩了。",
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
    """按配置返回模型工厂：openai 使用 ChatOpenAI，fake 使用脚本化假模型。"""
    if settings.llm_mode == "fake":
        return build_fake_model
    if settings.llm_mode == "openai":
        # 必填项校验统一在 Settings.__post_init__ 完成，这里只负责构造模型。
        def build_openai_model() -> ChatOpenAI:
            return ChatOpenAI(
                base_url=settings.openai_base_url,
                api_key=settings.openai_api_key,
                model=settings.openai_model,
                temperature=settings.openai_temperature,
                max_tokens=settings.openai_max_tokens,
            )

        return build_openai_model
    raise ConfigError(f"不支持的 LLM_MODE：{settings.llm_mode!r}。")


def resolve_context_window_tokens(
    model: BaseChatModel, configured_tokens: int | None
) -> int:
    """按 环境变量 > 模型 profile 的 max_input_tokens > 128,000 解析窗口。"""
    if configured_tokens is not None:
        return configured_tokens
    profile = getattr(model, "profile", None)
    if isinstance(profile, dict):
        max_input_tokens = profile.get("max_input_tokens")
        if (
            isinstance(max_input_tokens, int)
            and not isinstance(max_input_tokens, bool)
            and max_input_tokens > 0
        ):
            return max_input_tokens
    logger.warning(
        "模型 profile 无法识别 max_input_tokens，且未设置 "
        "GAME_AGENT_CONTEXT_WINDOW_TOKENS；上下文窗口回退为 %s tokens。",
        DEFAULT_CONTEXT_WINDOW_TOKENS,
    )
    return DEFAULT_CONTEXT_WINDOW_TOKENS


# 工具实现只返回业务错误字符串，不会抛异常；只有真正的瞬时 I/O 异常值得重试，
# 确定性错误（路径越界、内容超限等）既不会抛异常也不会被重复执行。
TRANSIENT_TOOL_ERRORS = (TimeoutError, ConnectionError)


def is_transient_tool_error(exc: Exception) -> bool:
    return isinstance(exc, TRANSIENT_TOOL_ERRORS)


def _tool_error_content(exc: Exception, request: ToolCallRequest) -> str:
    name = (request.tool_call or {}).get("name") or "工具"
    return f"{TOOL_ERROR_PREFIX}{name} 执行失败：{_short_error_text(exc)}"


def build_tool_middleware() -> list:
    """内置工具错误/重试中间件：瞬时异常有限重试，最终都以可读结果回给模型。"""
    return [
        # 外层：重试耗尽后由它把异常转成 status=error 的 ToolMessage。
        ToolErrorMiddleware(on_error=_tool_error_content),
        # 内层：只重试瞬时异常，确定性的 ValueError 等直接传给外层；
        # on_failure="error" 让耗尽后的异常交给外层 ToolErrorMiddleware。
        ToolRetryMiddleware(
            max_retries=1,
            retry_on=is_transient_tool_error,
            on_failure="error",
            initial_delay=0.2,
        ),
    ]


# 模型服务返回的错误转成可读中文；不把可能含密钥的原始鉴权文案透传给用户。
def describe_model_error(exc: BaseException) -> str | None:
    """把可识别的模型接入异常映射成用户可读的原因；无法识别时返回 None。"""
    if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return (
            "模型鉴权失败：请检查 OPENAI_API_KEY 是否正确，"
            "以及 OPENAI_BASE_URL 是否与密钥匹配。"
        )
    if isinstance(exc, openai.RateLimitError):
        return "模型服务限流：请稍后重试，并检查账户额度与速率限制。"
    if isinstance(exc, openai.APITimeoutError):
        return "模型请求超时：模型服务在限定时间内没有响应，请稍后重试。"
    if isinstance(exc, openai.APIConnectionError):
        return "无法连接模型服务：请检查 OPENAI_BASE_URL 和网络连接。"
    if isinstance(exc, openai.BadRequestError):
        return f"模型拒绝了本次请求：{_short_error_text(exc)}"
    if isinstance(exc, openai.APIStatusError):
        status = getattr(exc, "status_code", "?")
        return f"模型服务返回错误（HTTP {status}）：{_short_error_text(exc)}"
    if isinstance(exc, openai.OpenAIError):
        return f"模型调用失败：{_short_error_text(exc)}"
    if isinstance(exc, ConfigError):
        return f"模型配置错误：{exc}"
    return None


def _short_error_text(exc: BaseException, limit: int = 200) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    return text if len(text) <= limit else f"{text[:limit]}…"


def normalize_game_path(game_dir: Path, raw_path: str) -> str:
    """把模型给出的路径归一成游戏目录内的 POSIX 相对路径。

    工具与事件（``file.changed``）共用这一份归一化，``./index.html``、
    ``css/../index.html`` 都会变成真实的相对路径 ``index.html``。
    """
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
    return resolved.relative_to(game_dir).as_posix()


def build_tools(
    game_dir: Path, *, max_read_chars: int = DEFAULT_MAX_READ_CHARS
) -> tuple[list, ToolState]:
    """构造绑定到某个游戏目录的工具，并返回供 run 收集 finish 小结的状态。"""
    game_dir = game_dir.resolve()
    state: ToolState = {"finish_summary": None, "file_changed": False}

    def record_file_change() -> None:
        """成功改动文件后，之前 finish 的小结不再代表最终状态。"""
        state["file_changed"] = True
        state["finish_summary"] = None

    def resolve_path(raw_path: str) -> tuple[Path, str]:
        relative = normalize_game_path(game_dir, raw_path)
        resolved = (game_dir / relative).resolve()
        if has_internal_segment(relative):
            raise ValueError(f"不能读写内部文件：{relative}")
        if resolved.suffix.lower() not in ALLOWED_EXTENSIONS:
            raise ValueError(f"只允许操作 .html / .js / .css 文件：{relative}")
        return resolved, relative

    def game_file_paths() -> list[tuple[Path, str]]:
        """游戏目录内所有工具可见的游戏文件（去重、跳过符号链接外的路径）。"""
        found: dict[Path, str] = {}
        for path in sorted(game_dir.rglob("*")):
            if not path.is_file():
                continue
            resolved = path.resolve()
            if not resolved.is_relative_to(game_dir):
                continue
            relative = resolved.relative_to(game_dir).as_posix()
            if has_internal_segment(relative):
                continue
            if resolved.suffix.lower() not in ALLOWED_EXTENSIONS:
                continue
            found[resolved] = relative
        return list(found.items())

    def total_game_bytes(exclude: Path | None = None) -> int:
        total = 0
        for path, _relative in game_file_paths():
            if exclude is not None and path == exclude:
                continue
            try:
                total += path.stat().st_size
            except OSError:
                continue
        return total

    @tool
    def list_files() -> str:
        """列出当前游戏目录里可操作的 HTML/JS/CSS 文件（相对路径）。"""
        files = sorted(relative for _path, relative in game_file_paths())
        return "\n".join(files) if files else "（目录为空）"

    @tool
    def read_file(
        path: str, offset: int = 0, limit: int = max_read_chars
    ) -> str:
        """读取游戏目录内的文本文件；offset 为起始字符，单次最多返回配置的上限字符数。"""
        try:
            target, relative = resolve_path(path)
        except ValueError as exc:
            return f"{TOOL_ERROR_PREFIX}{exc}"
        if not target.is_file():
            return f"{TOOL_ERROR_PREFIX}文件不存在：{relative}"
        try:
            content = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return f"{TOOL_ERROR_PREFIX}无法读取 {relative}：{exc}"
        start = max(0, int(offset))
        count = max(1, min(int(limit), max_read_chars))
        chunk = content[start : start + count]
        if start >= len(content):
            return "（已读到文件末尾）"
        return chunk

    @tool
    def write_file(path: str, content: str) -> str:
        """把文本内容原子写入游戏目录内的 HTML/JS/CSS 文件（路径必须位于游戏目录内）。"""
        try:
            target, relative = resolve_path(path)
        except ValueError as exc:
            return f"{TOOL_ERROR_PREFIX}{exc}"
        if target == game_dir or target.is_dir():
            return f"{TOOL_ERROR_PREFIX}路径不是文件：{relative}"
        data = content.encode("utf-8")
        total = total_game_bytes(exclude=target) + len(data)
        if total > MAX_GAME_BYTES:
            return (
                f"{TOOL_ERROR_PREFIX}游戏文件总量将超过 3MB 上限"
                f"（当前其他文件 {total - len(data)} 字节，本次 {len(data)} 字节）。"
                "请精简内容后再写入。"
            )
        try:
            atomic_write(target, data)
        except OSError as exc:
            return f"{TOOL_ERROR_PREFIX}写入 {relative} 失败：{exc}"
        record_file_change()
        return f"已写入 {relative}（{len(data)} 字节）"

    @tool
    def edit_file(
        path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
    ) -> str:
        """在游戏文件内替换文本；old_string 必须在文件中唯一出现，或设置 replace_all=true。"""
        try:
            target, relative = resolve_path(path)
        except ValueError as exc:
            return f"{TOOL_ERROR_PREFIX}{exc}"
        if not target.is_file():
            return f"{TOOL_ERROR_PREFIX}文件不存在：{relative}"
        if not isinstance(old_string, str) or not old_string:
            return f"{TOOL_ERROR_PREFIX}old_string 不能为空。"
        if not isinstance(new_string, str):
            return f"{TOOL_ERROR_PREFIX}new_string 必须是字符串。"
        try:
            content = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return f"{TOOL_ERROR_PREFIX}无法读取 {relative}：{exc}"
        occurrences = content.count(old_string)
        if occurrences == 0:
            return f"{TOOL_ERROR_PREFIX}在 {relative} 中没有找到要替换的文本。"
        if occurrences > 1 and not replace_all:
            return (
                f"{TOOL_ERROR_PREFIX}要替换的文本在 {relative} 中出现 {occurrences} 次，"
                "请提供更长、唯一的上下文，或设置 replace_all=true。"
            )
        updated = content.replace(old_string, new_string)
        data = updated.encode("utf-8")
        total = total_game_bytes(exclude=target) + len(data)
        if total > MAX_GAME_BYTES:
            return (
                f"{TOOL_ERROR_PREFIX}游戏文件总量将超过 3MB 上限"
                f"（当前其他文件 {total - len(data)} 字节，修改后 {len(data)} 字节）。"
                "请精简内容后再修改。"
            )
        try:
            atomic_write(target, data)
        except OSError as exc:
            return f"{TOOL_ERROR_PREFIX}写入 {relative} 失败：{exc}"
        record_file_change()
        replaced = occurrences if replace_all else 1
        return f"已修改 {relative}（替换 {replaced} 处）"

    @tool
    def delete_file(path: str) -> str:
        """删除游戏目录内的 HTML/JS/CSS 文件。"""
        try:
            target, relative = resolve_path(path)
        except ValueError as exc:
            return f"{TOOL_ERROR_PREFIX}{exc}"
        if not target.is_file():
            return f"{TOOL_ERROR_PREFIX}文件不存在：{relative}"
        try:
            target.unlink()
        except OSError as exc:
            return f"{TOOL_ERROR_PREFIX}删除 {relative} 失败：{exc}"
        record_file_change()
        return f"已删除 {relative}"

    @tool
    def validate() -> str:
        """静态校验当前游戏：入口、基本 HTML 结构、外部资源引用与 JavaScript 语法。"""
        errors = validate_game(game_dir)
        if errors:
            detail = "\n".join(f"- {error}" for error in errors)
            return f"{TOOL_ERROR_PREFIX}校验未通过：\n{detail}"
        return "校验通过：index.html 结构正常，未发现外部资源引用，JavaScript 语法检查通过。"

    @tool
    def finish(summary: str) -> str:
        """结束本轮生成；summary 用一两句中文说明这一轮做了什么。

        校验未通过时不会结束本轮；本轮未改动游戏文件时跳过校验。
        """
        cleaned = summary.strip() if isinstance(summary, str) else ""
        if not cleaned:
            return f"{TOOL_ERROR_PREFIX}finish 需要提供一两句中文说明。"
        if state["file_changed"]:
            errors = validate_game(game_dir)
            if errors:
                detail = "\n".join(f"- {error}" for error in errors)
                return (
                    f"{TOOL_ERROR_PREFIX}校验未通过，本轮尚未结束。"
                    f"请修复以下问题后再次调用 validate 或 finish：\n{detail}"
                )
        state["finish_summary"] = cleaned
        return f"已结束本轮：{cleaned}"

    return (
        [list_files, read_file, write_file, edit_file, delete_file, validate, finish],
        state,
    )
