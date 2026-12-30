import { useEffect, useRef, useState } from "react";

import {
  cancelRun,
  createGame,
  deleteGame,
  fetchGame,
  fetchGames,
  logout,
  renameGame,
  sendMessage,
  type Game,
  type TimelineEvent,
} from "../api";
import { useGameStream } from "../useGameStream";
import { ChatPanel } from "./ChatPanel";
import { GameListPanel } from "./GameListPanel";
import { PreviewPanel } from "./PreviewPanel";

type Props = {
  onLoggedOut: () => void;
};

const EMPTY_EVENTS: TimelineEvent[] = [];

function messageOf(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

export function Workbench({ onLoggedOut }: Props) {
  const [busy, setBusy] = useState(false);
  const [games, setGames] = useState<Game[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [previewRevision, setPreviewRevision] = useState(0);
  const mobileGamesRef = useRef<HTMLDetailsElement>(null);
  const settledEventsRef = useRef<Set<string>>(new Set());

  const stream = useGameStream(selectedId);
  const streamMatches = stream.gameId === selectedId;
  const streamEvents = streamMatches ? stream.events : EMPTY_EVENTS;
  const streamReady = streamMatches && stream.ready;
  const streamError = streamMatches ? stream.error : null;
  const selectedGame = games.find((game) => game.id === selectedId) ?? null;
  const hasPreview = streamEvents.some(
    (event) => event.type === "file.changed" && event.path === "index.html",
  );

  useEffect(() => {
    let cancelled = false;
    fetchGames()
      .then((loaded) => {
        if (cancelled) return;
        setGames(loaded);
        setSelectedId((current) => current ?? loaded[0]?.id ?? null);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(messageOf(err, "无法加载游戏列表。"));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!selectedId || stream.gameId !== selectedId) return;
    let terminal = false;
    for (const event of stream.events) {
      if (
        event.type !== "run.finished" &&
        event.type !== "run.failed" &&
        event.type !== "run.cancelled"
      ) {
        continue;
      }
      const key = `${selectedId}:${event.seq}`;
      if (settledEventsRef.current.has(key)) continue;
      settledEventsRef.current.add(key);
      terminal = true;
      // 正常结束、失败或停止都可能已经写入文件，刷新预览展示最新版本。
      setPreviewRevision((value) => value + 1);
    }
    if (terminal) {
      setGames((previous) =>
        previous.map((game) =>
          game.id === selectedId ? { ...game, running: false } : game,
        ),
      );
    }
  }, [stream.events, stream.gameId, selectedId]);

  function closeMobileGames() {
    mobileGamesRef.current?.removeAttribute("open");
  }

  async function handleLogout() {
    if (busy) return;
    setBusy(true);
    try {
      await logout();
    } catch {
      // 即使退出请求失败也回到登录页；后续请求会再次要求登录。
    } finally {
      setBusy(false);
      onLoggedOut();
    }
  }

  async function handleCreate() {
    if (creating) return;
    setCreating(true);
    setError(null);
    try {
      const game = await createGame();
      setGames((previous) => [game, ...previous]);
      setSelectedId(game.id);
      closeMobileGames();
    } catch (err) {
      setError(messageOf(err, "新建游戏失败，请稍后重试。"));
    } finally {
      setCreating(false);
    }
  }

  function handleSelect(id: string) {
    setSelectedId(id);
    closeMobileGames();
    // 列表里的 running 可能是加载时的旧值；切到某个游戏时取一次真实状态。
    fetchGame(id)
      .then((updated) => {
        setGames((previous) =>
          previous.map((game) => (game.id === id ? updated : game)),
        );
      })
      .catch(() => {
        // 拿不到详情时保留列表里的状态，不打断当前操作。
      });
  }

  async function handleRename(id: string, title: string) {
    const updated = await renameGame(id, title);
    setGames((previous) =>
      previous.map((game) => (game.id === id ? updated : game)),
    );
    setError(null);
  }

  async function handleDelete(id: string) {
    try {
      await deleteGame(id);
    } catch (err) {
      setError(messageOf(err, "删除失败，请稍后重试。"));
      return;
    }
    setError(null);
    const index = games.findIndex((game) => game.id === id);
    const remaining = games.filter((game) => game.id !== id);
    setGames(remaining);
    if (selectedId === id) {
      // 删掉当前选中的游戏后，优先选中它后面的一个，其次前一个，最后回退到空状态。
      const next =
        remaining[index] ?? remaining[index - 1] ?? remaining[0] ?? null;
      setSelectedId(next ? next.id : null);
    }
  }

  async function handleSend(content: string) {
    if (!selectedId) throw new Error("请先选择游戏。");
    const gameId = selectedId;
    const wasRunning = games.find((game) => game.id === gameId)?.running ?? false;
    setGames((previous) =>
      previous.map((game) =>
        game.id === gameId ? { ...game, running: true } : game,
      ),
    );
    setError(null);
    try {
      await sendMessage(gameId, content);
    } catch (err) {
      // 409 等失败要恢复真实状态：向后端确认一次，避免把正在运行的游戏标成空闲。
      let stillRunning = wasRunning;
      try {
        const fresh = await fetchGame(gameId);
        stillRunning = fresh.running;
      } catch {
        // 详情也拿不到时回退到发送前的状态。
      }
      setGames((previous) =>
        previous.map((game) =>
          game.id === gameId ? { ...game, running: stillRunning } : game,
        ),
      );
      throw err;
    }
  }

  async function handleCancel() {
    if (!selectedId) throw new Error("请先选择游戏。");
    setError(null);
    try {
      // 停止是协作式的：run.cancelled 事件到达后输入框恢复；不要在这里
      // 抢先改状态，避免与新一轮运行的状态更新互相覆盖。
      await cancelRun(selectedId);
    } catch (err) {
      setError(messageOf(err, "停止失败，请稍后重试。"));
      throw err;
    }
  }

  const listProps = {
    games,
    selectedId,
    loading,
    creating,
    onSelect: handleSelect,
    onCreate: handleCreate,
    onRename: handleRename,
    onDelete: handleDelete,
  };

  return (
    <div className="workbench">
      <header className="topbar">
        <div className="brand" aria-label="小游戏工坊 / Game Agent">
          <span className="brand-name">小游戏工坊</span>
          <span className="brand-sub">/ Game Agent</span>
        </div>

        <details className="mobile-games" ref={mobileGamesRef}>
          <summary>游戏列表</summary>
          <div className="mobile-games-menu">
            <GameListPanel {...listProps} compact />
          </div>
        </details>

        <button
          type="button"
          className="ghost-button"
          onClick={handleLogout}
          disabled={busy}
        >
          {busy ? "正在退出…" : "退出登录"}
        </button>
      </header>

      {error ? (
        <div className="workbench-error" role="alert">
          {error}
        </div>
      ) : null}

      <main className="workspace">
        <aside className="panel games-panel" aria-label="游戏列表">
          <GameListPanel {...listProps} />
        </aside>
        <section className="panel chat-panel" aria-label="对话区">
          <ChatPanel
            game={selectedGame}
            events={streamEvents}
            running={selectedGame?.running ?? false}
            streamReady={streamReady}
            streamError={streamError}
            onSend={handleSend}
            onCancel={handleCancel}
          />
        </section>
        <section className="panel preview-panel" aria-label="预览区">
          <PreviewPanel
            gameId={selectedId}
            hasPreview={hasPreview}
            refreshKey={previewRevision}
          />
        </section>
      </main>
    </div>
  );
}
