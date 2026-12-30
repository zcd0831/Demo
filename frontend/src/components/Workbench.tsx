import { useEffect, useRef, useState } from "react";

import {
  createGame,
  deleteGame,
  fetchGames,
  logout,
  renameGame,
  type Game,
} from "../api";
import { ChatPanel } from "./ChatPanel";
import { GameListPanel } from "./GameListPanel";
import { PreviewPanel } from "./PreviewPanel";

type Props = {
  onLoggedOut: () => void;
};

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
  const mobileGamesRef = useRef<HTMLDetailsElement>(null);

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
          <ChatPanel />
        </section>
        <section className="panel preview-panel" aria-label="预览区">
          <PreviewPanel />
        </section>
      </main>
    </div>
  );
}
