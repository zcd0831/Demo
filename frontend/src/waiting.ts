import type { TimelineEvent } from "./api";
import { isTerminalRunEventType } from "./events";
import type { TimelineItem } from "./timeline";

/** 首字前等待占位对应的 item 形状；它只由前端派生，不进入事件日志。 */
export type WaitingTimelineItem = Extract<TimelineItem, { kind: "waiting" }>;

const CONTENT_DELTA_TYPES: ReadonlySet<string> = new Set([
  "assistant.delta",
  "reasoning.delta",
]);

function isRunContentEvent(event: TimelineEvent): boolean {
  // 旁白/思考增量要有实际文本；工具事件（含未来的 tool.progress）一律算真实内容。
  if (CONTENT_DELTA_TYPES.has(event.type)) return Boolean(event.text);
  return event.type.startsWith("tool.");
}

/**
 * 根据事件与运行状态推导首字前等待占位：
 * 最后一个 run 已开始、仍在运行、且还没有旁白/思考/工具内容时显示。
 * 已结束的历史 run、缺 startedAt 的旧事件都会安全降级。
 */
export function deriveWaitingItem(
  events: TimelineEvent[],
  running: boolean,
): WaitingTimelineItem | null {
  if (!running) return null;

  let startIndex = -1;
  for (let index = events.length - 1; index >= 0; index -= 1) {
    if (events[index].type === "run.started") {
      startIndex = index;
      break;
    }
  }
  if (startIndex === -1) return null;

  for (let index = startIndex + 1; index < events.length; index += 1) {
    const event = events[index];
    // 出现终态说明这个 run 已经结束，不能再显示进行中占位。
    if (isTerminalRunEventType(event.type)) return null;
    if (isRunContentEvent(event)) return null;
  }

  const started = events[startIndex];
  const startedAt =
    typeof started.startedAt === "number" &&
    Number.isFinite(started.startedAt)
      ? started.startedAt
      : null;
  return {
    key: `waiting-${started.seq}`,
    kind: "waiting",
    runId: started.runId ?? "",
    startedAt,
  };
}
