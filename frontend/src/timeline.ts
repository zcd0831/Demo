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
      /** 中断来源：取消显示“已取消”，失败/超时显示“已中断”；只影响 pending 卡文案。 */
      interruptedKind?: "cancelled" | "interrupted";
      /** 参数仍在生成时的进度；存在时这张卡显示为 pending 卡，不展示参数原文。 */
      pending?: {
        argsChars: number;
        path?: string;
        elapsedMs: number;
        /** 该调用首个参数分片的开始时间（epoch 毫秒）；旧事件缺失时由前端反推。 */
        startedAt?: number;
      };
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
  /** 最近一个 run.started 事件；首字前占位据此判断 run 边界与开始时间。 */
  lastRunStarted: TimelineEvent | null;
  /** 最后一个 run 是否已经出现可替换首字前占位的内容（非空旁白或任意 tool.* 事件）。 */
  lastRunHasContent: boolean;
  finishedByCall: Map<string, TimelineEvent>;
  terminalRuns: Set<string>;
  /** 已经出现过 tool.started 的调用；之后的进度事件只用于展示前过滤，不再新增卡。 */
  startedCalls: Set<string>;
};

function emptyTimelineState(gameId: string | null): TimelineState {
  return {
    gameId,
    processedCount: 0,
    lastSeq: 0,
    settled: [],
    tail: [],
    lastRunStarted: null,
    lastRunHasContent: false,
    finishedByCall: new Map(),
    terminalRuns: new Set(),
    startedCalls: new Set(),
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
  let startedCalls = base.startedCalls;
  let lastRunStarted = base.lastRunStarted;
  let lastRunHasContent = base.lastRunHasContent;
  // 重新开始时 base 的集合都是新建的，可以直接写；继续追加时按需复制，
  // 保证不会改动已经渲染给 React 的旧状态。
  let settledOwned = !canContinue;
  let tailOwned = !canContinue;
  let finishedOwned = !canContinue;
  let terminalOwned = !canContinue;
  let startedOwned = !canContinue;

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
  const ownStarted = () => {
    if (!startedOwned) {
      startedCalls = new Set(startedCalls);
      startedOwned = true;
    }
  };

  const applyFinishedToTools = (event: TimelineEvent) => {
    const key = callKeyOf(event);
    let found = false;
    for (const item of tail) {
      if (item.kind === "tool" && item.callKey === key && !item.pending) {
        found = true;
        break;
      }
    }
    if (!found) return;
    ownTail();
    for (let index = 0; index < tail.length; index += 1) {
      const item = tail[index];
      if (item.kind === "tool" && item.callKey === key && !item.pending) {
        tail[index] = { ...item, finished: event, interrupted: false };
      }
    }
  };

  const markRunInterrupted = (
    runId: string,
    interruptedKind: "cancelled" | "interrupted",
  ) => {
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
        tail[index] = { ...item, interrupted: true, interruptedKind };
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
      markRunInterrupted(
        event.runId,
        event.type === "run.cancelled" ? "cancelled" : "interrupted",
      );
    }

    // 首字前占位只被非空旁白或任意工具事件替换；思考内容不参与。
    if (
      event.type.startsWith("tool.") ||
      (event.type === "assistant.delta" && Boolean(event.text))
    ) {
      lastRunHasContent = true;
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
        lastRunStarted = event;
        lastRunHasContent = false;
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
      case "tool.progress": {
        if (!event.callId) break;
        const callKey = callKeyOf(event);
        // 已经有 tool.started 的调用只显示正式卡：回放/重连时忽略多余进度。
        if (startedCalls.has(callKey)) break;
        const argsChars =
          typeof event.argsChars === "number" && Number.isFinite(event.argsChars)
            ? Math.max(0, Math.floor(event.argsChars))
            : 0;
        const elapsedMs =
          typeof event.elapsedMs === "number" && Number.isFinite(event.elapsedMs)
            ? Math.max(0, Math.floor(event.elapsedMs))
            : 0;
        const path =
          typeof event.path === "string" && event.path ? event.path : undefined;
        const startedAt =
          typeof event.startedAt === "number" && Number.isFinite(event.startedAt)
            ? Math.floor(event.startedAt)
            : undefined;
        const name = event.name || "工具";
        let pendingIndex = -1;
        for (let index = 0; index < tail.length; index += 1) {
          const item = tail[index];
          if (item.kind === "tool" && item.callKey === callKey && item.pending) {
            pendingIndex = index;
            break;
          }
        }
        if (pendingIndex >= 0) {
          const existing = tail[pendingIndex];
          if (existing.kind !== "tool" || !existing.pending) break;
          const previous = existing.pending;
          const nextStartedAt =
            previous.startedAt === undefined
              ? startedAt
              : startedAt === undefined
                ? previous.startedAt
                : Math.min(previous.startedAt, startedAt);
          const next = {
            argsChars: Math.max(previous.argsChars, argsChars),
            path: path ?? previous.path,
            elapsedMs: Math.max(previous.elapsedMs, elapsedMs),
            startedAt: nextStartedAt,
          };
          if (
            next.argsChars === previous.argsChars &&
            next.path === previous.path &&
            next.elapsedMs === previous.elapsedMs &&
            next.startedAt === previous.startedAt &&
            name === existing.name
          ) {
            break;
          }
          ownTail();
          tail[pendingIndex] = { ...existing, name, pending: next };
        } else {
          ownTail();
          tail.push({
            key: `tool-${callKey}`,
            kind: "tool",
            name,
            args: undefined,
            pending: { argsChars, path, elapsedMs, startedAt },
            runId: event.runId ?? "",
            callKey,
          });
        }
        break;
      }
      case "tool.started": {
        if (!event.callId) break;
        const callKey = callKeyOf(event);
        if (startedCalls.has(callKey)) break;
        ownStarted();
        startedCalls.add(callKey);
        const finished = finishedByCall.get(callKey);
        let pendingIndex = -1;
        for (let index = 0; index < tail.length; index += 1) {
          const item = tail[index];
          if (item.kind === "tool" && item.callKey === callKey && item.pending) {
            pendingIndex = index;
            break;
          }
        }
        ownTail();
        let key = `tool-${callKey}`;
        if (pendingIndex >= 0) {
          const pendingItem = tail[pendingIndex];
          key = pendingItem.key;
          // 移到最后再放入正式卡：最终顺序与 tool.started 的到达顺序一致，
          // 同时沿用 pending 卡的 key，React 会复用同一张卡。
          tail.splice(pendingIndex, 1);
        }
        tail.push({
          key,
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
    lastRunStarted,
    lastRunHasContent,
    finishedByCall,
    terminalRuns,
    startedCalls,
  };
}
