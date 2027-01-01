import type { TimelineEvent } from "./api";
import { isTerminalRunEventType } from "./events";

export type TimelineItem =
  | { key: string; kind: "user"; content: string }
  | { key: string; kind: "reasoning"; runId: string; text: string }
  | { key: string; kind: "assistant"; runId: string; text: string }
  | {
      key: string;
      kind: "tool";
      name: string;
      args: unknown;
      finished?: TimelineEvent;
      /** 所在 run 已结束（失败/取消/重启中断）但缺少工具结果。 */
      interrupted?: boolean;
      /** 内部字段：只用于把同一调用的 finished 事件对应回这张卡，不渲染。 */
      runId: string;
      callKey: string;
    }
  | { key: string; kind: "file"; path: string; summary: string }
  | {
      key: string;
      kind: "summary";
      compressedMessages: number;
      summaryLength: number;
    }
  | { key: string; kind: "final"; summary: string }
  | { key: string; kind: "failure"; message: string }
  | { key: string; kind: "cancelled" }
  | {
      key: string;
      kind: "waiting";
      runId: string;
      /** run.started 的开始时间（epoch 毫秒）；旧事件缺失时为 null，降级为不显示秒数。 */
      startedAt: number | null;
    };

export type TimelineState = {
  gameId: string | null;
  processedCount: number;
  lastSeq: number;
  /** 已结算的前缀：所在 run 不再是最后一个 run，后续流式事件不会改动它。 */
  settled: TimelineItem[];
  /** 正在流式追加的尾部：最后一个 run 的 item，可能随新事件增长或更新。 */
  tail: TimelineItem[];
  finishedByCall: Map<string, TimelineEvent>;
  terminalRuns: Set<string>;
};

function emptyTimelineState(gameId: string | null): TimelineState {
  return {
    gameId,
    processedCount: 0,
    lastSeq: 0,
    settled: [],
    tail: [],
    finishedByCall: new Map(),
    terminalRuns: new Set(),
  };
}

function callKeyOf(event: TimelineEvent): string {
  return `${event.runId ?? ""}:${event.callId ?? ""}`;
}

/**
 * 增量构造时间线：事件只会追加，所以已经结算的前缀保持原数组和 item 引用，
 * 流式增量只改动最后一个 run 的尾部。这样 React 可以稳定复用旧 item，
 * 不会在每个增量上重建整条时间线。
 */
export function advanceTimeline(
  previous: TimelineState | null,
  gameId: string | null,
  events: TimelineEvent[],
): TimelineState {
  const canContinue =
    previous !== null &&
    previous.gameId === gameId &&
    previous.processedCount <= events.length &&
    (previous.processedCount === 0 ||
      events[previous.processedCount - 1]?.seq === previous.lastSeq);
  const base = canContinue ? previous : emptyTimelineState(gameId);
  if (base.processedCount === events.length) return base;

  let settled = base.settled;
  let tail = base.tail;
  let finishedByCall = base.finishedByCall;
  let terminalRuns = base.terminalRuns;
  // 重新开始时 base 的集合都是新建的，可以直接写；继续追加时按需复制，
  // 保证不会改动已经渲染给 React 的旧状态。
  let settledOwned = !canContinue;
  let tailOwned = !canContinue;
  let finishedOwned = !canContinue;
  let terminalOwned = !canContinue;

  const ownSettled = () => {
    if (!settledOwned) {
      settled = [...settled];
      settledOwned = true;
    }
  };
  const ownTail = () => {
    if (!tailOwned) {
      tail = [...tail];
      tailOwned = true;
    }
  };
  const ownFinished = () => {
    if (!finishedOwned) {
      finishedByCall = new Map(finishedByCall);
      finishedOwned = true;
    }
  };
  const ownTerminal = () => {
    if (!terminalOwned) {
      terminalRuns = new Set(terminalRuns);
      terminalOwned = true;
    }
  };

  const applyFinishedToTools = (event: TimelineEvent) => {
    const key = callKeyOf(event);
    let found = false;
    for (const item of tail) {
      if (item.kind === "tool" && item.callKey === key) {
        found = true;
        break;
      }
    }
    if (!found) return;
    ownTail();
    for (let index = 0; index < tail.length; index += 1) {
      const item = tail[index];
      if (item.kind === "tool" && item.callKey === key) {
        tail[index] = { ...item, finished: event, interrupted: false };
      }
    }
  };

  const markRunInterrupted = (runId: string) => {
    let found = false;
    for (const item of tail) {
      if (
        item.kind === "tool" &&
        item.runId === runId &&
        !item.finished &&
        !item.interrupted
      ) {
        found = true;
        break;
      }
    }
    if (!found) return;
    ownTail();
    for (let index = 0; index < tail.length; index += 1) {
      const item = tail[index];
      if (
        item.kind === "tool" &&
        item.runId === runId &&
        !item.finished &&
        !item.interrupted
      ) {
        tail[index] = { ...item, interrupted: true };
      }
    }
  };

  for (
    let eventIndex = base.processedCount;
    eventIndex < events.length;
    eventIndex += 1
  ) {
    const event = events[eventIndex];

    if (isTerminalRunEventType(event.type) && event.runId) {
      ownTerminal();
      terminalRuns.add(event.runId);
      markRunInterrupted(event.runId);
    }

    switch (event.type) {
      case "run.started": {
        // 新的 run 开始后，上一个 run 的 item 就全部结算了；item 引用保持不变。
        if (tail.length > 0) {
          ownSettled();
          settled.push(...tail);
        }
        tail = [
          { key: `user-${event.seq}`, kind: "user", content: event.content ?? "" },
        ];
        tailOwned = true;
        break;
      }
      case "reasoning.delta": {
        const text = event.text ?? "";
        if (!text) break;
        const last = tail[tail.length - 1];
        if (last && last.kind === "reasoning" && last.runId === event.runId) {
          ownTail();
          tail[tail.length - 1] = { ...last, text: last.text + text };
        } else {
          ownTail();
          tail.push({
            key: `reasoning-${event.seq}`,
            kind: "reasoning",
            runId: event.runId ?? "",
            text,
          });
        }
        break;
      }
      case "assistant.delta": {
        const text = event.text ?? "";
        if (!text) break;
        const last = tail[tail.length - 1];
        if (last && last.kind === "assistant" && last.runId === event.runId) {
          ownTail();
          tail[tail.length - 1] = { ...last, text: last.text + text };
        } else {
          ownTail();
          tail.push({
            key: `assistant-${event.seq}`,
            kind: "assistant",
            runId: event.runId ?? "",
            text,
          });
        }
        break;
      }
      case "tool.started": {
        if (!event.callId) break;
        const callKey = callKeyOf(event);
        const finished = finishedByCall.get(callKey);
        ownTail();
        tail.push({
          key: `tool-${event.seq}`,
          kind: "tool",
          name: event.name ?? "工具",
          args: event.args,
          finished,
          // 重启/异常中断时工具结果可能没来得及落盘；run 已终态就不应再显示“执行中”。
          interrupted:
            !finished && Boolean(event.runId && terminalRuns.has(event.runId)),
          runId: event.runId ?? "",
          callKey,
        });
        break;
      }
      case "tool.finished": {
        if (event.callId) {
          ownFinished();
          finishedByCall.set(callKeyOf(event), event);
        }
        applyFinishedToTools(event);
        break;
      }
      case "file.changed": {
        if (!event.path) break;
        ownTail();
        tail.push({
          key: `file-${event.seq}`,
          kind: "file",
          path: event.path,
          summary: event.summary ?? `已更新 ${event.path}`,
        });
        break;
      }
      case "context.summarized": {
        ownTail();
        tail.push({
          key: `summary-${event.seq}`,
          kind: "summary",
          compressedMessages: event.compressedMessages ?? 0,
          summaryLength: event.summaryLength ?? 0,
        });
        break;
      }
      case "run.finished": {
        ownTail();
        tail.push({
          key: `final-${event.seq}`,
          kind: "final",
          summary: event.summary ?? "本轮已完成。",
        });
        break;
      }
      case "run.failed": {
        ownTail();
        tail.push({
          key: `failure-${event.seq}`,
          kind: "failure",
          message: event.error ?? "运行失败。",
        });
        break;
      }
      case "run.cancelled": {
        ownTail();
        tail.push({
          key: `cancelled-${event.seq}`,
          kind: "cancelled",
        });
        break;
      }
      default:
        break;
    }
  }

  return {
    ...base,
    gameId,
    processedCount: events.length,
    lastSeq: events[events.length - 1]?.seq ?? 0,
    settled,
    tail,
    finishedByCall,
    terminalRuns,
  };
}
