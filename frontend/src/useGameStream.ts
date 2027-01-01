import { useEffect, useState } from "react";

import { fetchEvents, type TimelineEvent } from "./api";

export type GameStreamState = {
  /** 当前这份事件属于哪个游戏；切换游戏时用来丢弃旧数据。 */
  gameId: string | null;
  events: TimelineEvent[];
  ready: boolean;
  error: string | null;
};

const EMPTY_STATE: GameStreamState = {
  gameId: null,
  events: [],
  ready: false,
  error: null,
};

/**
 * 订阅一个游戏的完整事件时间线：先加载持久化历史，再从历史末尾的 seq
 * 接上 SSE 实时流。这样刷新页面或切换游戏后时间线立刻可回放，也不会
 * 因为历史查询和 SSE 建连之间的空档丢掉事件。
 *
 * 断线时浏览器的 EventSource 会自动重连，并带上 `Last-Event-ID`；后端
 * 会从这个序号之后补发。按 seq 去重保证重连与补发都不会重复渲染。
 */
export function useGameStream(gameId: string | null): GameStreamState {
  const [state, setState] = useState<GameStreamState>(EMPTY_STATE);

  useEffect(() => {
    if (!gameId) {
      setState(EMPTY_STATE);
      return;
    }

    const id = gameId;
    let cancelled = false;
    let source: EventSource | null = null;
    let opened = false;
    let frameId: number | null = null;
    const pendingEvents: TimelineEvent[] = [];
    setState({ gameId: id, events: [], ready: false, error: null });

    // SSE 的逐条消息先按动画帧合并，再一次性写入事件列表，避免同一帧里的
    // 多个增量触发多次时间线渲染。
    function flushPendingEvents() {
      frameId = null;
      if (pendingEvents.length === 0) return;
      const batch = pendingEvents.splice(0);
      setState((previous) => {
        if (previous.gameId !== id) return previous;
        let lastSeq =
          previous.events.length > 0
            ? previous.events[previous.events.length - 1].seq
            : 0;
        let nextEvents: TimelineEvent[] | null = null;
        for (const event of batch) {
          // 历史补发与自动重连都可能重复送来已渲染的事件，按 seq 丢弃。
          if (event.seq <= lastSeq) continue;
          if (!nextEvents) nextEvents = [...previous.events];
          nextEvents.push(event);
          lastSeq = event.seq;
        }
        return nextEvents ? { ...previous, events: nextEvents } : previous;
      });
    }

    function queueEvent(event: TimelineEvent) {
      pendingEvents.push(event);
      if (frameId === null) {
        frameId = requestAnimationFrame(flushPendingEvents);
      }
    }

    async function start() {
      let history: TimelineEvent[];
      try {
        history = await fetchEvents(id, 0);
      } catch (error) {
        if (cancelled) return;
        setState((previous) =>
          previous.gameId === id
            ? {
                ...previous,
                ready: false,
                error:
                  error instanceof Error && error.message
                    ? error.message
                    : "无法加载事件历史，请稍后重试。",
              }
            : previous,
        );
        return;
      }
      if (cancelled) return;

      const lastSeq = history.length > 0 ? history[history.length - 1].seq : 0;
      setState({ gameId: id, events: history, ready: false, error: null });

      const stream = new EventSource(
        `/api/games/${encodeURIComponent(id)}/stream?afterSeq=${lastSeq}`,
      );
      source = stream;

      stream.onopen = () => {
        opened = true;
        setState((previous) =>
          previous.gameId === id
            ? { ...previous, ready: true, error: null }
            : previous,
        );
      };

      stream.onmessage = (message) => {
        let event: TimelineEvent;
        try {
          event = JSON.parse(message.data) as TimelineEvent;
        } catch {
          return;
        }
        if (!event || typeof event.seq !== "number") return;
        queueEvent(event);
      };

      stream.onerror = () => {
        // EventSource 会在网络恢复后自动重连；期间保留已有时间线。
        setState((previous) =>
          previous.gameId === id
            ? {
                ...previous,
                ready: false,
                error: opened
                  ? "事件流连接中断，正在自动重连…"
                  : "无法连接事件流，请稍后重试。",
              }
            : previous,
        );
      };
    }

    void start();

    return () => {
      cancelled = true;
      if (frameId !== null) cancelAnimationFrame(frameId);
      pendingEvents.length = 0;
      source?.close();
    };
  }, [gameId]);

  return state;
}
