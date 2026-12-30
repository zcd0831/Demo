import { useEffect, useState } from "react";

import type { TimelineEvent } from "./api";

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
 * 订阅一个游戏的实时事件流。调用方应在发送消息前确保 ready 为 true：
 * 后端默认只推送订阅之后的新事件，因此先建连再 POST 才不会丢掉 run.started。
 * 历史回放、断线续传与刷新恢复留给后续 ticket。
 */
export function useGameStream(gameId: string | null): GameStreamState {
  const [state, setState] = useState<GameStreamState>(EMPTY_STATE);

  useEffect(() => {
    if (!gameId) {
      setState(EMPTY_STATE);
      return;
    }

    setState({ gameId, events: [], ready: false, error: null });
    const source = new EventSource(
      `/api/games/${encodeURIComponent(gameId)}/stream`,
    );
    let opened = false;

    source.onopen = () => {
      opened = true;
      setState((previous) =>
        previous.gameId === gameId
          ? { ...previous, ready: true, error: null }
          : previous,
      );
    };

    source.onmessage = (message) => {
      let event: TimelineEvent;
      try {
        event = JSON.parse(message.data) as TimelineEvent;
      } catch {
        return;
      }
      if (!event || typeof event.seq !== "number") return;
      setState((previous) => {
        if (previous.gameId !== gameId) return previous;
        const last = previous.events[previous.events.length - 1];
        if (last && last.seq >= event.seq) return previous;
        return { ...previous, events: [...previous.events, event] };
      });
    };

    source.onerror = () => {
      setState((previous) =>
        previous.gameId === gameId
          ? {
              ...previous,
              ready: false,
              error: opened
                ? "事件流连接中断，请刷新页面重试。"
                : "无法连接事件流，请稍后重试。",
            }
          : previous,
      );
    };

    return () => {
      source.close();
    };
  }, [gameId]);

  return state;
}
