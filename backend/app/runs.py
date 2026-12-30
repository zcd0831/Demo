"""一次生成 run 的生命周期、消息持久化与 SSE 推送。"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from langchain.agents import create_agent
from langchain.agents.middleware import SummarizationMiddleware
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

from .agent import SYSTEM_PROMPT, MessageFactory, build_tools
from .events import EventLog
from .games import GameNotFound, GameStore

logger = logging.getLogger(__name__)

MESSAGES_FILENAME = "messages.json"


@dataclass(slots=True)
class _ActiveRun:
    run_id: str
    game_id: str


class RunConflict(RuntimeError):
    """同一个游戏同时只允许一个运行中的 run。"""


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
    temp_path = game_dir / f".{MESSAGES_FILENAME}.{secrets.token_hex(4)}.tmp"
    try:
        temp_path.write_text(content, encoding="utf-8")
        temp_path.replace(game_dir / MESSAGES_FILENAME)
    finally:
        temp_path.unlink(missing_ok=True)


def _content_text(content: Any) -> str:
    """把消息内容（字符串或内容块列表）归一成纯文本。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    return ""


def _last_assistant_text(messages: list) -> str:
    for message in reversed(messages):
        if isinstance(message, AIMessage):
            text = _content_text(message.content).strip()
            if text:
                return text
    return ""


class RunManager:
    """维护运行中的 run，并在独立线程里驱动 LangChain Agent。"""

    def __init__(
        self,
        store: GameStore,
        events: EventLog,
        model_factory: MessageFactory,
    ) -> None:
        self._store = store
        self._events = events
        self._model_factory = model_factory
        self._active: dict[str, _ActiveRun] = {}
        self._lock = threading.Lock()

    def is_running(self, game_id: str) -> bool:
        with self._lock:
            return game_id in self._active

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
                {"type": "run.started", "runId": run_id, "content": content},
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
                self._events.append(
                    game_id,
                    {
                        "type": "run.failed",
                        "runId": run_id,
                        "error": f"运行失败：{exc}",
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
        tools, tool_state = build_tools(game_dir)
        model = self._model_factory()
        agent = create_agent(
            model=model,
            tools=tools,
            system_prompt=SYSTEM_PROMPT,
            # 长对话自动把旧消息压缩成摘要，保留最近 20 条；摘要复用同一个模型实例。
            middleware=[
                SummarizationMiddleware(
                    model=model,
                    trigger=("tokens", 20000),
                    keep=("messages", 20),
                )
            ],
        )

        latest_messages = messages
        started_calls: dict[str, tuple[str, dict[str, Any], float]] = {}
        started_call_ids: set[str] = set()
        stop_requested = False

        stream = agent.astream(
            {"messages": messages},
            stream_mode=["messages", "updates", "values"],
            version="v2",
        )
        try:
            async for item in stream:
                kind = item["type"]
                data = item["data"]

                if kind == "messages":
                    message, metadata = data
                    node = metadata.get("langgraph_node") if isinstance(metadata, dict) else None
                    if node != "model":
                        continue
                    if not isinstance(message, (AIMessage, AIMessageChunk)):
                        continue
                    text = _content_text(message.content)
                    if text:
                        self._events.append(
                            game_id,
                            {"type": "assistant.delta", "runId": run_id, "text": text},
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
                                len(latest_messages),
                            )
                        for message in update.get("messages", []):
                            if node == "model" and isinstance(message, AIMessage):
                                for call in message.tool_calls:
                                    call_id = call.get("id") or ""
                                    if not call_id or call_id in started_call_ids:
                                        continue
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

                                if name == "write_file" and ok:
                                    path = args.get("path")
                                    if isinstance(path, str) and path:
                                        content = args.get("content")
                                        size = (
                                            len(content.encode("utf-8"))
                                            if isinstance(content, str)
                                            else 0
                                        )
                                        self._events.append(
                                            game_id,
                                            {
                                                "type": "file.changed",
                                                "runId": run_id,
                                                "path": path,
                                                "summary": f"已写入 {path}（{size} 字节）",
                                            },
                                        )
                                if name == "finish" and ok and tool_state["finish_summary"]:
                                    stop_requested = True
                    continue

                if kind == "values":
                    candidate = data.get("messages")
                    if isinstance(candidate, list):
                        latest_messages = candidate
                        _write_messages(game_dir, latest_messages)
                    if stop_requested and tool_state["finish_summary"]:
                        break
        finally:
            await stream.aclose()

        _write_messages(game_dir, latest_messages)
        summary = tool_state["finish_summary"] or _last_assistant_text(latest_messages)
        self._events.append(
            game_id,
            {
                "type": "run.finished",
                "runId": run_id,
                "summary": summary or "本轮已完成。",
            },
        )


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

    @router.get("/{game_id}/stream")
    async def stream_events(
        game_id: str,
        request: Request,
        after_seq: int | None = Query(default=None, alias="afterSeq", ge=0),
    ) -> StreamingResponse:
        require_game(game_id)

        # 未指定 afterSeq 时只推送订阅之后的新事件；指定后先补发历史。
        start_seq = after_seq if after_seq is not None else events.last_seq(game_id)

        async def event_stream():
            last_seq = start_seq
            while True:
                if await request.is_disconnected():
                    return
                for event in events.list_after(game_id, last_seq):
                    last_seq = event["seq"]
                    yield (
                        f"id: {event['seq']}\n"
                        f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                    )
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
