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
import { messageOf } from "../errors";
import { isTerminalRunEventType } from "../events";
import { readStoredValue, writeStoredValue } from "../storage";
import { useGameStream } from "../useGameStream";
import { BrandMark } from "./BrandMark";
import { ChatPanel } from "./ChatPanel";
import { ConfirmDialog } from "./ConfirmDialog";
import { GameListPanel } from "./GameListPanel";
import { PreviewPanel } from "./PreviewPanel";

type Props = {
  onLoggedOut: () => void;
  /** 点击品牌返回首页。 */
  onHome: () => void;
  /** 游戏列表加载失败时无法展示工作台内容，交由应用壳回退首页。 */
  onLoadFailed: () => void;
  /** 从首页新建游戏进入时，优先选中的游戏；通过其它入口进入时为空。 */
  initialSelectedGameId?: string | null;
};

const EMPTY_EVENTS: TimelineEvent[] = [];

// 记住上次选中的游戏，刷新页面或重新登录后恢复；游戏运行在沙箱 iframe 中，
// 无法读写宿主存储，不违反预览隔离约定。
const SELECTED_GAME_KEY = "game-agent:selected-game";

export function Workbench({
  onLoggedOut,
  onHome,
  onLoadFailed,
  initialSelectedGameId = null,
}: Props) {
  const [busy, setBusy] = useState(false);
  const [games, setGames] = useState<Game[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [previewRevision, setPreviewRevision] = useState(0);
  // 删除前先确认：保存待删除的游戏，由确认对话框决定是否真正发出 DELETE。
  const [pendingDelete, setPendingDelete] = useState<Game | null>(null);
  const mobileGamesRef = useRef<HTMLDetailsElement>(null);
  const settledEventsRef = useRef<Set<string>>(new Set());
  const storedSelectionRef = useRef<string | null>(
    readStoredValue("local", SELECTED_GAME_KEY),
  );
  // 只在进入工作台时取一次：之后沿用工作台自己的选中持久化规则。
  const preferredSelectionRef = useRef<string | null>(initialSelectedGameId);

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
        // 优先选中调用方指定的游戏（从首页新建时），否则恢复上次选中的游戏；
        // 两者都已失效时退回列表第一个。
        setSelectedId((current) => {
          if (current && loaded.some((game) => game.id === current)) {
            return current;
          }
          const preferred = preferredSelectionRef.current;
          if (preferred && loaded.some((game) => game.id === preferred)) {
            return preferred;
          }
          const stored = storedSelectionRef.current;
          if (stored && loaded.some((game) => game.id === stored)) {
            return stored;
          }
          return loaded[0]?.id ?? null;
        });
      })
      .catch(() => {
        if (cancelled) return;
        // 拿不到游戏列表就没有可展示的工作台内容：不展示未授权/半成品
        // 页面，交由应用壳回退到首页（会话存储无效时也走这条兜底）。
        onLoadFailed();
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [onLoadFailed]);

  useEffect(() => {
    if (!selectedId) return;
    storedSelectionRef.current = selectedId;
    writeStoredValue("local", SELECTED_GAME_KEY, selectedId);
  }, [selectedId]);

  // 时间线加载完成或 SSE 重连成功后，向后端确认一次 running，
  // 校正断线/重启期间变化的运行状态。
  useEffect(() => {
    if (!selectedId || !streamReady) return;
    let cancelled = false;
    fetchGame(selectedId)
      .then((updated) => {
        if (cancelled) return;
        setGames((previous) =>
          previous.map((game) => (game.id === selectedId ? updated : game)),
        );
      })
      .catch(() => {
        // 拿不到详情时保留列表里的状态，不打断当前操作。
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId, streamReady]);

  useEffect(() => {
    if (!selectedId || stream.gameId !== selectedId) return;
    const latest = stream.events[stream.events.length - 1];
    if (!latest) return;
    if (!isTerminalRunEventType(latest.type)) return;
    const key = `${selectedId}:${latest.seq}`;
    if (settledEventsRef.current.has(key)) return;
    settledEventsRef.current.add(key);
    // 只有时间线末尾的终态事件才代表当前这轮结束；历史里更早的终态事件
    // 不代表现在没有 run 在运行。正常结束、失败或停止都可能写入文件，
    // 刷新预览展示最新版本。
    setPreviewRevision((value) => value + 1);
    setGames((previous) =>
      previous.map((game) =>
        game.id === selectedId ? { ...game, running: false } : game,
      ),
    );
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
  }

  async function handleRename(id: string, title: string) {
    const updated = await renameGame(id, title);
    setGames((previous) =>
      previous.map((game) => (game.id === id ? updated : game)),
    );
    setError(null);
  }

  function requestDelete(game: Game) {
    setPendingDelete(game);
  }

  function handleConfirmDelete() {
    const target = pendingDelete;
    if (!target) return;
    // 确认后与原来的浏览器 confirm 一样立即关闭对话框，再异步删除。
    setPendingDelete(null);
    void handleDelete(target.id);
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
    onDeleteRequest: requestDelete,
  };

  return (
    <div className="workbench">
      <header className="topbar">
        <button
          type="button"
          className="brand brand-button"
          aria-label="返回首页：小游戏工坊"
          onClick={onHome}
        >
          <BrandMark className="brand-mark" />
          <span className="brand-name">小游戏工坊</span>
        </button>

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

      {pendingDelete ? (
        <ConfirmDialog
          title="删除游戏"
          description={`确定删除「${pendingDelete.title}」吗？游戏文件会一并删除，无法恢复。`}
          confirmLabel="删除"
          onConfirm={handleConfirmDelete}
          onCancel={() => setPendingDelete(null)}
        />
      ) : null}
    </div>
  );
}
