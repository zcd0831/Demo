"""模型流式生成工具参数时的进度记录。

把同一条模型消息里的 ``tool_call_chunks`` 按调用累积、节流并生成
``tool.progress`` 事件；只用于时间线展示，不参与工具执行、参数校验或
工具调用计数。
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

# 同一工具调用的参数进度事件最多每 500ms 发一条；首个分片立即发。
TOOL_PROGRESS_INTERVAL_SECONDS = 0.5
# 从尚未完整的参数 JSON 里尽力解析 path 字段；只取完整闭合的字符串。
TOOL_PROGRESS_PATH_PATTERN = re.compile(r'"path"\s*:\s*"((?:[^"\\]|\\.)*)"')

EmitEvent = Callable[[dict[str, Any]], None]


@dataclass(slots=True)
class _ToolCallProgress:
    """一个工具调用已累积的参数、开始时间与节流状态。"""

    name: str
    args: str
    first_at: float
    started_at: int
    last_emitted_at: float


def tool_progress_path(args: str) -> str | None:
    """从部分/完整参数文本里尽力解析 path；解析不到时返回 None。"""
    match = TOOL_PROGRESS_PATH_PATTERN.search(args)
    if match is None:
        return None
    try:
        value = json.loads(f'"{match.group(1)}"')
    except ValueError:
        return None
    return value if isinstance(value, str) and value else None


class ToolProgressRecorder:
    """累积一条 run 内的工具参数分片，并按调用节流发出进度事件。

    当前模型消息的 ``tool_call_chunks`` 只在首个分片带 id，后续分片按
    index 归属；消息结束后调用 :meth:`reset_message`，下一条消息重新从
    index 0 编号。
    """

    def __init__(self, run_id: str, emit: EmitEvent) -> None:
        self._run_id = run_id
        self._emit = emit
        self._calls: dict[str, _ToolCallProgress] = {}
        self._call_ids_by_index: dict[int, str] = {}

    def reset_message(self) -> None:
        """结束当前模型消息的分片归属，供下一条消息重新编号。"""
        self._call_ids_by_index.clear()

    def record_chunks(self, chunks: Any) -> None:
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
                    call_id = self._call_ids_by_index.get(index)
            if not isinstance(call_id, str) or not call_id:
                continue
            if isinstance(index, int):
                self._call_ids_by_index[index] = call_id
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
            progress = self._calls.get(call_id)
            if progress is None:
                progress = _ToolCallProgress(
                    name=name if isinstance(name, str) else "",
                    args=fragment,
                    first_at=now,
                    started_at=int(time.time() * 1000),
                    last_emitted_at=now,
                )
                self._calls[call_id] = progress
                # 首个分片立即发一条，让时间线在参数生成开始时就有反馈。
                self._emit_progress(call_id, progress, now)
                continue
            name_completed = False
            if isinstance(name, str) and name and not progress.name:
                progress.name = name
                name_completed = True
            if fragment:
                progress.args += fragment
            elif not name_completed:
                # 参数没有增长：不发事件，也不发心跳。
                continue
            # 名称首次补全立即发；同一分片带来的参数增长合并进这一条事件。
            if (
                name_completed
                or now - progress.last_emitted_at >= TOOL_PROGRESS_INTERVAL_SECONDS
            ):
                self._emit_progress(call_id, progress, now)

    def _emit_progress(
        self, call_id: str, progress: _ToolCallProgress, now: float
    ) -> None:
        payload: dict[str, Any] = {
            "type": "tool.progress",
            "runId": self._run_id,
            "callId": call_id,
            "name": progress.name,
            "argsChars": len(progress.args),
            "elapsedMs": max(0, int((now - progress.first_at) * 1000)),
            # 调用的首个参数分片时间（epoch 毫秒），刷新/重连后据此还原已耗时。
            "startedAt": progress.started_at,
        }
        path = tool_progress_path(progress.args)
        if path:
            payload["path"] = path
        self._emit(payload)
        progress.last_emitted_at = now
