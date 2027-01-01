"""一次生成 run 的生命周期、消息持久化与 SSE 推送。"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from langchain.agents import create_agent
from langchain.agents.middleware import SummarizationMiddleware, ToolCallLimitMiddleware
from langchain.agents.middleware.tool_call_limit import ToolCallLimitExceededError
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    RemoveMessage,
    ToolMessage,
    messages_from_dict,
    messages_to_dict,
)
from pydantic import BaseModel, field_validator

from .agent import (
    FILE_CHANGE_TOOLS,
    NO_CHANGE_SUMMARY,
    SYSTEM_PROMPT,
    TOOL_ERROR_PREFIX,
    MessageFactory,
    ToolState,
    build_tool_middleware,
    build_tools,
    describe_model_error,
    normalize_game_path,
    resolve_context_window_tokens,
)
from .config import (
    DEFAULT_MAX_READ_CHARS,
    DEFAULT_MAX_TOOL_CALLS_PER_RUN,
    DEFAULT_RUN_TIMEOUT_SECONDS,
)
from .events import EventLog
from .games import GameNotFound, GameStore
from .storage import atomic_write

logger = logging.getLogger(__name__)

MESSAGES_FILENAME = "messages.json"

# 摘要触发阈值占模型上下文窗口的比例。
SUMMARIZE_AT_WINDOW_FRACTION = 0.8
DEFAULT_MESSAGES_TO_KEEP = 20

# 终态事件：出现后这个 run 不再被视为进行中。
TERMINAL_EVENT_TYPES = frozenset({"run.finished", "run.failed", "run.cancelled"})
# 进程重启时给中断 run 补的失败说明。
INTERRUPTED_RUN_ERROR = "服务重启导致本轮运行中断，本轮已标记为失败；可以继续发送消息。"

# 同一工具调用的参数进度事件最多每 500ms 发一条；首个分片立即发。
TOOL_PROGRESS_INTERVAL_SECONDS = 0.5
# 从尚未完整的参数 JSON 里尽力解析 path 字段；只取完整闭合的字符串。
TOOL_PROGRESS_PATH_PATTERN = re.compile(r'"path"\s*:\s*"((?:[^"\\]|\\.)*)"')

# 工具工厂可注入：生产使用 build_tools，测试可包一层慢工具验证取消时机。
ToolsFactory = Callable[[Path], tuple[list, ToolState]]


@dataclass(slots=True)
class _ActiveRun:
    run_id: str
    game_id: str
    cancel_event: threading.Event = field(default_factory=threading.Event)
    loop: asyncio.AbstractEventLoop | None = None
    cancel_waiter: asyncio.Event | None = None


class RunConflict(RuntimeError):
    """同一个游戏同时只允许一个运行中的 run。"""


@dataclass(slots=True)
class _ToolCallProgress:
    """一个工具调用已累积的参数与节流状态；只用于展示，不参与执行。"""

    name: str
    args: str
    first_at: float
    last_emitted_at: float


def _tool_progress_path(args: str) -> str | None:
    """从部分/完整参数文本里尽力解析 path；解析不到时返回 None。"""
    match = TOOL_PROGRESS_PATH_PATTERN.search(args)
    if match is None:
        return None
    try:
        value = json.loads(f'"{match.group(1)}"')
    except ValueError:
        return None
    return value if isinstance(value, str) and value else None


def load_messages(game_dir: Path) -> list:
    """从 messages.json 还原 LangChain 消息；缺失或损坏时按无历史处理。"""
    try:
        raw = json.loads((game_dir / MESSAGES_FILENAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    try:
        messages = messages_from_dict(raw)
    except Exception:  # noqa: BLE001 - 序列化损坏时宁可从头开始，也不让应用崩溃
        return []
    return list(messages)


def _write_messages(game_dir: Path, messages: list) -> None:
    data = messages_to_dict(messages)
    content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    atomic_write(game_dir / MESSAGES_FILENAME, content)


# 不同 provider 把“思考内容”放在不同的 best-effort 字段里；只读不写。
REASONING_KEYS = ("reasoning_content", "reasoning", "reasoning_text", "thinking")
REASONING_BLOCK_TYPES = frozenset({"reasoning", "thinking"})


def _reasoning_value_text(value: Any) -> str:
    """把 reasoning 字段的值（字符串/字典/内容块列表）归一成纯文本。"""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("content", "text", "reasoning", "thinking"):
            text = _reasoning_value_text(value.get(key))
            if text:
                return text
        return ""
    if isinstance(value, list):
        return "".join(_reasoning_value_text(item) for item in value)
    return ""


def _reasoning_text(message: Any) -> str:
    """best-effort 读取消息/chunk 中的思考内容。

    ChatOpenAI 只保留标准字段，真实 DeepSeek 端点可能拿不到 reasoning_content；
    这里兼容 additional_kwargs、response_metadata 以及 reasoning 内容块。
    """
    for container in (
        getattr(message, "additional_kwargs", None),
        getattr(message, "response_metadata", None),
    ):
        if not isinstance(container, dict):
            continue
        for key in REASONING_KEYS:
            if key in container:
                text = _reasoning_value_text(container[key])
                if text:
                    return text

    content = getattr(message, "content", None)
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") not in REASONING_BLOCK_TYPES:
                continue
            parts.append(
                _reasoning_value_text(
                    block.get("reasoning")
                    or block.get("thinking")
                    or block.get("text")
                )
            )
        return "".join(parts)
    return ""


def _content_text(content: Any) -> str:
    """把消息内容（字符串或内容块列表）归一成纯文本，跳过思考内容块。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                if block.get("type") in REASONING_BLOCK_TYPES:
                    continue
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    return ""


def _sanitize_messages(messages: list) -> list:
    """丢弃最后一条缺少配对 ToolMessage 的 AIMessage，避免下一轮请求被 400 拒绝。

    正常步骤的状态总是成对的；停止/失败发生在模型步骤中途时，最后一条
    AIMessage 可能带着尚未执行的 tool_calls。此时整条 AIMessage 与它已经
    产生的孤儿 ToolMessage 一并丢弃，其余已完成步骤保留。
    """
    last_ai_index: int | None = None
    for index in range(len(messages) - 1, -1, -1):
        if isinstance(messages[index], AIMessage):
            last_ai_index = index
            break
    if last_ai_index is None:
        return messages
    last_ai = messages[last_ai_index]
    call_ids = {
        call.get("id")
        for call in last_ai.tool_calls
        if isinstance(call.get("id"), str) and call.get("id")
    }
    if not call_ids:
        return messages
    answered_ids = {
        message.tool_call_id
        for message in messages[last_ai_index + 1 :]
        if isinstance(message, ToolMessage)
    }
    if call_ids.issubset(answered_ids):
        return messages
    return [
        message
        for index, message in enumerate(messages)
        if index != last_ai_index
        and not (
            isinstance(message, ToolMessage)
            and message.tool_call_id in call_ids
        )
    ]


class RunManager:
    """维护运行中的 run，并在独立线程里驱动 LangChain Agent。"""

    def __init__(
        self,
        store: GameStore,
        events: EventLog,
        model_factory: MessageFactory,
        *,
        run_timeout_seconds: float = DEFAULT_RUN_TIMEOUT_SECONDS,
        max_read_chars: int = DEFAULT_MAX_READ_CHARS,
        max_tool_calls_per_run: int = DEFAULT_MAX_TOOL_CALLS_PER_RUN,
        context_window_tokens: int | None = None,
        tools_factory: ToolsFactory | None = None,
    ) -> None:
        self._store = store
        self._events = events
        self._model_factory = model_factory
        self._run_timeout_seconds = run_timeout_seconds
        self._max_tool_calls_per_run = max_tool_calls_per_run
        self._context_window_tokens = context_window_tokens
        self._tools_factory = tools_factory or partial(
            build_tools, max_read_chars=max_read_chars
        )
        self._active: dict[str, _ActiveRun] = {}
        self._lock = threading.Lock()

    def recover_interrupted_runs(self) -> None:
        """进程启动时收尾上次被中断的 run。

        运行态只在内存里；进程被杀后事件日志会停在某个 run.started 之后，
        没有终态事件。这里补一条 run.failed 让时间线有明确结局，并丢弃
        消息状态里缺少配对工具结果的 AIMessage，保证下一轮请求能被模型
        接口接受。已完成的历史事件与消息保持不变。
        """
        for game in self._store.list():
            try:
                self._recover_game(game.id)
            except OSError:
                logger.exception("恢复游戏 %s 的中断 run 失败", game.id)

    def _recover_game(self, game_id: str) -> None:
        records = self._events.list_after(game_id, 0)
        interrupted_run_id: str | None = None
        for record in records:
            kind = record.get("type")
            run_id = record.get("runId")
            if kind == "run.started" and isinstance(run_id, str):
                interrupted_run_id = run_id
            elif (
                interrupted_run_id is not None
                and kind in TERMINAL_EVENT_TYPES
                and run_id == interrupted_run_id
            ):
                interrupted_run_id = None
        if interrupted_run_id is None:
            return

        self._events.append(
            game_id,
            {
                "type": "run.failed",
                "runId": interrupted_run_id,
                "error": INTERRUPTED_RUN_ERROR,
            },
        )
        game_dir = self._store.directory(game_id)
        messages = load_messages(game_dir)
        sanitized = _sanitize_messages(messages)
        if len(sanitized) != len(messages):
            _write_messages(game_dir, sanitized)

    def is_running(self, game_id: str) -> bool:
        with self._lock:
            return game_id in self._active

    def cancel(self, game_id: str) -> bool:
        """请求停止当前 run；由 run 自己的 asyncio 循环协作式处理。"""
        with self._lock:
            active = self._active.get(game_id)
            if active is None:
                return False
            active.cancel_event.set()
            loop = active.loop
            waiter = active.cancel_waiter
        if loop is not None and waiter is not None:
            try:
                loop.call_soon_threadsafe(waiter.set)
            except RuntimeError:
                # 事件循环已关闭，run 正在收尾；停止标志仍然有效。
                pass
        return True

    def start_run(self, game_id: str, content: str) -> str:
        """启动一次 run；重复发送抛出 RunConflict。"""
        game = self._store.get(game_id)
        game_dir = self._store.directory(game_id)

        with self._lock:
            if game_id in self._active:
                raise RunConflict(game_id)
            run_id = f"run_{secrets.token_urlsafe(12)}"
            messages = load_messages(game_dir)
            messages.append(HumanMessage(content=content))
            _write_messages(game_dir, messages)
            self._events.append(
                game_id,
                {
                    "type": "run.started",
                    "runId": run_id,
                    "content": content,
                    # 首字前占位按开始时间在线计时，也用于刷新/重连后的回放。
                    "startedAt": int(time.time() * 1000),
                },
            )
            self._active[game_id] = _ActiveRun(run_id=run_id, game_id=game_id)
            thread = threading.Thread(
                target=self._run_thread,
                args=(game.id, run_id, game_dir, messages),
                name=f"game-run-{game_id}",
                daemon=True,
            )
            thread.start()
        return run_id

    def _complete_active(
        self,
        game_id: str,
        run_id: str,
        event: dict[str, Any],
    ) -> None:
        """在同一把锁里移除 active 并追加终态事件。

        这样前端一看到终态事件，后端就已经允许同一个游戏立即开始下一轮。
        """
        with self._lock:
            active = self._active.get(game_id)
            if active is not None and active.run_id == run_id:
                self._active.pop(game_id, None)
            self._events.append(game_id, event)

    def _run_thread(
        self,
        game_id: str,
        run_id: str,
        game_dir: Path,
        messages: list,
    ) -> None:
        try:
            asyncio.run(self._execute_run(game_id, run_id, game_dir, messages))
        except Exception as exc:  # noqa: BLE001 - 运行失败需要落成事件而不是静默消失
            logger.exception("游戏 %s 的 run %s 失败", game_id, run_id)
            try:
                self._complete_active(
                    game_id,
                    run_id,
                    {
                        "type": "run.failed",
                        "runId": run_id,
                        "error": describe_model_error(exc) or f"运行失败：{exc}",
                    },
                )
            except OSError:
                logger.exception("写入 run.failed 事件失败")
        finally:
            with self._lock:
                active = self._active.get(game_id)
                if active is not None and active.run_id == run_id:
                    self._active.pop(game_id, None)

    def _emit_summarized(
        self,
        game_id: str,
        run_id: str,
        update_messages: list,
        previous_count: int,
    ) -> None:
        """摘要中间件更新状态时发出 context.summarized 事件。"""
        summary_message = next(
            (
                message
                for message in update_messages
                if isinstance(message, HumanMessage)
                and message.additional_kwargs.get("lc_source") == "summarization"
            ),
            None,
        )
        if summary_message is None:
            return
        preserved_count = sum(
            1 for message in update_messages if not isinstance(message, RemoveMessage)
        ) - 1  # 保留的消息里去掉摘要消息自身
        self._events.append(
            game_id,
            {
                "type": "context.summarized",
                "runId": run_id,
                "compressedMessages": max(0, previous_count - preserved_count),
                "summaryLength": len(_content_text(summary_message.content)),
            },
        )

    async def _execute_run(
        self,
        game_id: str,
        run_id: str,
        game_dir: Path,
        messages: list,
    ) -> None:
        tools, tool_state = self._tools_factory(game_dir)
        model = self._model_factory()
        context_window = resolve_context_window_tokens(
            model, self._context_window_tokens
        )
        summarize_after_tokens = max(
            1, int(context_window * SUMMARIZE_AT_WINDOW_FRACTION)
        )
        agent = create_agent(
            model=model,
            tools=tools,
            system_prompt=SYSTEM_PROMPT,
            # 内置工具错误/重试中间件 + 长对话自动把旧消息压缩成摘要（按模型窗口的
            # 0.8 倍触发，保留最近 20 条；摘要复用同一个模型实例）+ 工具调用次数上限。
            middleware=[
                *build_tool_middleware(),
                SummarizationMiddleware(
                    model=model,
                    trigger=("tokens", summarize_after_tokens),
                    keep=("messages", DEFAULT_MESSAGES_TO_KEEP),
                ),
                ToolCallLimitMiddleware(
                    run_limit=self._max_tool_calls_per_run,
                    exit_behavior="error",
                ),
            ],
        )

        # 把取消信号接到当前线程的事件循环上：其他线程只能设置 threading.Event，
        # 这里登记 asyncio.Event，供流循环在等待下一个事件时被唤醒。
        loop = asyncio.get_running_loop()
        cancel_waiter = asyncio.Event()
        with self._lock:
            active = self._active.get(game_id)
            if active is not None and active.run_id == run_id:
                active.loop = loop
                active.cancel_waiter = cancel_waiter
                if active.cancel_event.is_set():
                    cancel_waiter.set()

        state: dict[str, Any] = {"messages": messages}
        outcome = "finished"
        error: str | None = None
        try:
            async with asyncio.timeout(self._run_timeout_seconds):
                outcome = await self._consume_stream(
                    game_id,
                    run_id,
                    game_dir,
                    agent,
                    messages,
                    tool_state,
                    cancel_waiter,
                    state,
                )
        except TimeoutError:
            outcome = "failed"
            error = f"运行超时（超过 {self._run_timeout_seconds:g} 秒），本轮已停止。"
        except ToolCallLimitExceededError:
            outcome = "failed"
            error = f"本轮工具调用超过 {self._max_tool_calls_per_run} 次上限，已停止。"
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 模型或工具异常要落成可读失败
            logger.exception("游戏 %s 的 run %s 失败", game_id, run_id)
            outcome = "failed"
            error = describe_model_error(exc) or f"运行失败：{exc}"

        # 停止/失败时可能停在模型步骤中途：把不完整的 AIMessage 丢掉再落盘。
        final_messages = _sanitize_messages(state["messages"])
        _write_messages(game_dir, final_messages)

        if outcome == "finished" and not tool_state["finish_summary"]:
            if tool_state["file_changed"]:
                # 本轮成功改过文件：必须有一次通过静态校验的 finish。
                outcome = "failed"
                error = "本轮没有通过静态校验的 finish，请重试并重新调用 finish。"
            else:
                # 纯对话轮次自然结束：未改动文件，无需静态校验。
                tool_state["finish_summary"] = NO_CHANGE_SUMMARY

        if outcome == "finished":
            event = {
                "type": "run.finished",
                "runId": run_id,
                "summary": tool_state["finish_summary"],
            }
        elif outcome == "cancelled":
            event = {"type": "run.cancelled", "runId": run_id}
        else:
            event = {
                "type": "run.failed",
                "runId": run_id,
                "error": error or "运行失败。",
            }
        self._complete_active(game_id, run_id, event)

    async def _consume_stream(
        self,
        game_id: str,
        run_id: str,
        game_dir: Path,
        agent: Any,
        messages: list,
        tool_state: ToolState,
        cancel_waiter: asyncio.Event,
        state: dict[str, Any],
    ) -> str:
        started_calls: dict[str, tuple[str, dict[str, Any], float]] = {}
        started_call_ids: set[str] = set()
        progress_calls: dict[str, _ToolCallProgress] = {}
        # 当前模型消息里的 tool_call_chunks 只在首个分片带 id，后续分片按 index 归属。
        chunk_call_ids: dict[int, str] = {}

        def emit_tool_progress(call_id: str, progress: _ToolCallProgress) -> None:
            now = time.perf_counter()
            payload: dict[str, Any] = {
                "type": "tool.progress",
                "runId": run_id,
                "callId": call_id,
                "name": progress.name,
                "argsChars": len(progress.args),
                "elapsedMs": max(0, int((now - progress.first_at) * 1000)),
            }
            path = _tool_progress_path(progress.args)
            if path:
                payload["path"] = path
            self._events.append(game_id, payload)
            progress.last_emitted_at = now

        def record_tool_call_chunks(chunks: Any) -> None:
            if not chunks:
                return
            for raw in chunks:
                if not isinstance(raw, dict):
                    continue
                index = raw.get("index")
                call_id = raw.get("id")
                name = raw.get("name")
                if not isinstance(call_id, str) or not call_id:
                    if isinstance(index, int):
                        call_id = chunk_call_ids.get(index)
                if not isinstance(call_id, str) or not call_id:
                    continue
                if isinstance(index, int):
                    chunk_call_ids[index] = call_id
                raw_args = raw.get("args")
                if isinstance(raw_args, str):
                    fragment = raw_args
                elif raw_args is None:
                    fragment = ""
                else:
                    fragment = json.dumps(
                        raw_args, ensure_ascii=False, separators=(",", ":")
                    )
                now = time.perf_counter()
                progress = progress_calls.get(call_id)
                if progress is None:
                    progress = _ToolCallProgress(
                        name=name if isinstance(name, str) else "",
                        args=fragment,
                        first_at=now,
                        last_emitted_at=now,
                    )
                    progress_calls[call_id] = progress
                    # 首个分片立即发一条，让时间线在参数生成开始时就有反馈。
                    emit_tool_progress(call_id, progress)
                    continue
                if isinstance(name, str) and name and not progress.name:
                    progress.name = name
                if not fragment:
                    # 参数没有增长：不发事件，也不发心跳。
                    continue
                progress.args += fragment
                if now - progress.last_emitted_at >= TOOL_PROGRESS_INTERVAL_SECONDS:
                    emit_tool_progress(call_id, progress)
        # 模型已经发出 tool_calls、工具步骤尚未整体完成时为 True。
        in_tool_step = False
        # 已收到某个步骤的 updates，在等对应的 values 把完整状态写回；
        # 此时不能因为取消而丢掉已完成步骤。
        awaiting_step_values = False
        # 已收到 finish 或取消，等 values 把完整步骤写回后就停。
        stopping_after_tool_step = False
        finish_requested = False
        outcome = "finished"

        def can_stop_now() -> bool:
            """没有进行中的模型/工具步骤时，取消立即生效。"""
            return not (
                in_tool_step or awaiting_step_values or stopping_after_tool_step
            )

        stream = agent.astream(
            {"messages": messages},
            stream_mode=["messages", "updates", "values"],
            version="v2",
        )
        iterator = stream.__aiter__()
        pending: asyncio.Task | None = None
        try:
            while True:
                if pending is None and cancel_waiter.is_set() and can_stop_now():
                    outcome = "cancelled"
                    break
                if pending is None:
                    pending = asyncio.create_task(iterator.__anext__())
                waiters: set[asyncio.Task] = {pending}
                cancel_task: asyncio.Task | None = None
                if not cancel_waiter.is_set():
                    cancel_task = asyncio.create_task(cancel_waiter.wait())
                    waiters.add(cancel_task)
                done, _ = await asyncio.wait(
                    waiters, return_when=asyncio.FIRST_COMPLETED
                )

                cancel_triggered = False
                if cancel_task is not None:
                    cancel_task.cancel()
                    cancel_triggered = cancel_task in done
                if (
                    cancel_triggered
                    and pending not in done
                    and can_stop_now()
                ):
                    # 正在模型流式输出：立即取消本次模型调用，未完成的助手消息丢弃。
                    pending.cancel()
                    outcome = "cancelled"
                    break

                if pending not in done:
                    continue
                try:
                    item = pending.result()
                except StopAsyncIteration:
                    pending = None
                    break
                except BaseException:
                    pending = None
                    raise
                pending = None

                kind = item["type"]
                data = item["data"]

                if kind == "messages":
                    message, metadata = data
                    node = (
                        metadata.get("langgraph_node")
                        if isinstance(metadata, dict)
                        else None
                    )
                    if node != "model":
                        continue
                    if not isinstance(message, (AIMessage, AIMessageChunk)):
                        continue
                    reasoning = _reasoning_text(message)
                    if reasoning:
                        self._events.append(
                            game_id,
                            {"type": "reasoning.delta", "runId": run_id, "text": reasoning},
                        )
                    text = _content_text(message.content)
                    if text:
                        self._events.append(
                            game_id,
                            {"type": "assistant.delta", "runId": run_id, "text": text},
                        )
                    if isinstance(message, AIMessageChunk):
                        record_tool_call_chunks(
                            getattr(message, "tool_call_chunks", None)
                        )
                    continue

                if kind == "updates":
                    for node, update in data.items():
                        if not isinstance(update, dict):
                            continue
                        if node == "SummarizationMiddleware.before_model":
                            self._emit_summarized(
                                game_id,
                                run_id,
                                update.get("messages", []),
                                len(state["messages"]),
                            )
                        for message in update.get("messages", []):
                            if node == "model" and isinstance(message, AIMessage):
                                if message.tool_calls:
                                    in_tool_step = True
                                new_calls = [
                                    call
                                    for call in message.tool_calls
                                    if (call.get("id") or "")
                                    and call.get("id") not in started_call_ids
                                ]
                                if (
                                    len(started_call_ids) + len(new_calls)
                                    > self._max_tool_calls_per_run
                                ):
                                    # 这一批会被 ToolCallLimitMiddleware 拦下并
                                    # 使 run 失败，不能把未执行的调用记为已开始。
                                    continue
                                for call in new_calls:
                                    call_id = call.get("id") or ""
                                    started_call_ids.add(call_id)
                                    name = call.get("name") or ""
                                    args = call.get("args")
                                    if not isinstance(args, dict):
                                        args = {}
                                    started_calls[call_id] = (name, args, time.perf_counter())
                                    self._events.append(
                                        game_id,
                                        {
                                            "type": "tool.started",
                                            "runId": run_id,
                                            "callId": call_id,
                                            "name": name,
                                            "args": args,
                                        },
                                    )
                            elif node == "tools" and isinstance(message, ToolMessage):
                                call_id = message.tool_call_id
                                info = started_calls.get(call_id)
                                name = message.name or (info[0] if info else "")
                                args = info[1] if info else {}
                                elapsed_ms = (
                                    int((time.perf_counter() - info[2]) * 1000)
                                    if info
                                    else 0
                                )
                                ok = getattr(message, "status", "success") != "error"
                                result_text = _content_text(message.content)
                                payload: dict[str, Any] = {
                                    "type": "tool.finished",
                                    "runId": run_id,
                                    "callId": call_id,
                                    "name": name,
                                    "ok": ok,
                                    "durationMs": elapsed_ms,
                                }
                                if ok:
                                    payload["result"] = result_text
                                else:
                                    payload["error"] = result_text
                                self._events.append(game_id, payload)

                                if (
                                    name in FILE_CHANGE_TOOLS
                                    and ok
                                    and not result_text.startswith(TOOL_ERROR_PREFIX)
                                ):
                                    path = args.get("path")
                                    if isinstance(path, str) and path:
                                        # 与工具共用同一份路径归一化：模型写
                                        # ./index.html 时事件必须是真实相对路径 index.html。
                                        try:
                                            event_path = normalize_game_path(
                                                game_dir, path
                                            )
                                        except ValueError:
                                            event_path = path
                                        self._events.append(
                                            game_id,
                                            {
                                                "type": "file.changed",
                                                "runId": run_id,
                                                "path": event_path,
                                                "summary": result_text
                                                or f"已更新 {event_path}",
                                            },
                                        )
                                if name == "finish" and ok and tool_state["finish_summary"]:
                                    finish_requested = True
                        if node == "tools":
                            in_tool_step = False
                            awaiting_step_values = True
                            if finish_requested or cancel_waiter.is_set():
                                stopping_after_tool_step = True
                        elif node == "model":
                            # 这条模型消息的流式分片已经结束，下一条消息的
                            # tool_call_chunks 会重新从 index 0 开始编号。
                            chunk_call_ids.clear()
                            awaiting_step_values = True
                    continue

                if kind == "values":
                    candidate = data.get("messages")
                    if isinstance(candidate, list):
                        state["messages"] = candidate
                        _write_messages(game_dir, candidate)
                    awaiting_step_values = False
                    if stopping_after_tool_step:
                        outcome = "finished" if finish_requested else "cancelled"
                        break
                    continue
        finally:
            if pending is not None:
                pending.cancel()
                with suppress(Exception, asyncio.CancelledError):
                    await pending
            with suppress(Exception, asyncio.CancelledError):
                await stream.aclose()
        return outcome


class MessagePayload(BaseModel):
    content: str

    @field_validator("content")
    @classmethod
    def normalize_content(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("消息不能为空。")
        return cleaned


def create_runs_router(
    store: GameStore,
    runs: RunManager,
    events: EventLog,
) -> APIRouter:
    router = APIRouter(prefix="/api/games", tags=["runs"])

    def require_game(game_id: str) -> None:
        try:
            store.get(game_id)
        except GameNotFound as exc:
            raise HTTPException(status_code=404, detail="游戏不存在") from exc

    @router.post("/{game_id}/messages")
    def send_message(game_id: str, payload: MessagePayload) -> dict[str, str]:
        require_game(game_id)
        try:
            run_id = runs.start_run(game_id, payload.content)
        except GameNotFound as exc:
            raise HTTPException(status_code=404, detail="游戏不存在") from exc
        except RunConflict as exc:
            raise HTTPException(
                status_code=409,
                detail="该游戏正在生成中，请等待本轮结束再发送。",
            ) from exc
        return {"runId": run_id}

    @router.post("/{game_id}/cancel", status_code=204)
    def cancel_run(game_id: str) -> Response:
        require_game(game_id)
        # 幂等：run 可能刚好已经结束，停止请求视为成功。
        runs.cancel(game_id)
        return Response(status_code=204)

    @router.get("/{game_id}/events")
    def list_events(
        game_id: str,
        after_seq: int = Query(default=0, alias="afterSeq", ge=0),
    ) -> dict[str, Any]:
        """返回 seq 大于 afterSeq 的持久化事件，按 seq 升序。"""
        require_game(game_id)
        return {"events": events.list_after(game_id, after_seq)}

    @router.get("/{game_id}/stream")
    async def stream_events(
        game_id: str,
        request: Request,
        after_seq: int | None = Query(default=None, alias="afterSeq", ge=0),
    ) -> StreamingResponse:
        require_game(game_id)

        # afterSeq 与浏览器自动重连带的 Last-Event-ID 都表示“已收到的最后
        # 序号”；两者同时出现时取更靠后的进度，避免重发旧事件。
        replay_from = after_seq
        last_event_id = request.headers.get("last-event-id")
        if last_event_id is not None:
            try:
                header_seq = int(last_event_id.strip())
            except ValueError:
                header_seq = None
            if header_seq is not None and header_seq >= 0:
                replay_from = (
                    header_seq if replay_from is None else max(replay_from, header_seq)
                )

        async def event_stream():
            # 未指定起点时只推送订阅之后的新事件；起点在开始推流时确定，
            # 避免路由返回后、生成器启动前产生的事件被跳过。
            last_seq = (
                replay_from if replay_from is not None else events.last_seq(game_id)
            )
            # 空游戏的流没有业务事件可发。先发一个注释帧，让浏览器和反向代理
            # 不必等到下一条业务事件才拿到响应体/触发 EventSource.onopen。
            yield ": connected\n\n"
            last_heartbeat = time.monotonic()
            while True:
                if await request.is_disconnected():
                    return
                for event in events.list_after(game_id, last_seq):
                    last_seq = event["seq"]
                    yield (
                        f"id: {event['seq']}\n"
                        f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                    )
                if time.monotonic() - last_heartbeat >= 15:
                    # 定期的心跳注释帧可以防止空闲连接被代理/浏览器回收。
                    yield ": keepalive\n\n"
                    last_heartbeat = time.monotonic()
                await asyncio.sleep(0.05)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return router
