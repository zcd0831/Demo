import type { TimelineItem, TimelineState } from "./timeline";

/** 首字前等待占位对应的 item 形状；它只由前端派生，不进入事件日志。 */
export type WaitingTimelineItem = Extract<TimelineItem, { kind: "waiting" }>;

/** 出现后就代表本轮已有真实内容、可以替换首字前占位的 item。 */
const CONTENT_ITEM_KINDS: ReadonlySet<TimelineItem["kind"]> = new Set([
  "assistant",
  "tool",
]);

/**
 * 从时间线状态推导首字前等待占位：
 * 最后一个 run 已开始、仍在运行、未进入终态，且最后一条 run 的尾部还没有
 * 旁白或工具内容时显示。思考内容不算替换占位的内容；已结束的历史 run、
 * 缺 startedAt 的旧事件都会安全降级。
 */
export function deriveWaitingItem(
  state: TimelineState,
  running: boolean,
): WaitingTimelineItem | null {
  if (!running) return null;
  const started = state.lastRunStarted;
  if (started === null) return null;
  // 出现终态说明这个 run 已经结束，不能再显示进行中占位。
  if (state.terminalRuns.has(started.runId ?? "")) return null;
  // 最后一条 run 的尾部已有旁白/工具卡，或收到过对应的内容事件
  // （含无法渲染成卡片的旧 tool 事件）后，占位由真实内容替换。
  if (
    state.lastRunHasContent ||
    state.tail.some((item) => CONTENT_ITEM_KINDS.has(item.kind))
  ) {
    return null;
  }
  const startedAt =
    typeof started.startedAt === "number" &&
    Number.isFinite(started.startedAt)
      ? started.startedAt
      : null;
  return {
    key: `waiting-${started.seq}`,
    kind: "waiting",
    startedAt,
  };
}
