import { useState, type FormEvent } from "react";

import type { Game } from "../api";
import { messageOf } from "../errors";

type Props = {
  games: Game[];
  selectedId: string | null;
  loading?: boolean;
  creating?: boolean;
  /** 窄屏顶部下拉里不重复显示面板标题。 */
  compact?: boolean;
  onSelect: (id: string) => void;
  onCreate: () => void;
  onRename: (id: string, title: string) => Promise<void>;
  onDelete: (id: string) => void;
};

export function GameListPanel({
  games,
  selectedId,
  loading = false,
  creating = false,
  compact = false,
  onSelect,
  onCreate,
  onRename,
  onDelete,
}: Props) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);
  const [renameError, setRenameError] = useState<string | null>(null);

  function startRename(game: Game) {
    setEditingId(game.id);
    setDraft(game.title);
    setRenameError(null);
  }

  function cancelRename() {
    setEditingId(null);
    setDraft("");
    setRenameError(null);
  }

  async function submitRename(event: FormEvent<HTMLFormElement>, gameId: string) {
    event.preventDefault();
    if (saving) return;
    const title = draft.trim();
    if (title.length === 0) {
      setRenameError("标题不能为空。");
      return;
    }
    if (title.length > 80) {
      setRenameError("标题最长 80 个字符。");
      return;
    }
    setSaving(true);
    setRenameError(null);
    try {
      await onRename(gameId, title);
      setEditingId(null);
      setDraft("");
    } catch (err) {
      setRenameError(messageOf(err, "改名失败，请稍后重试。"));
    } finally {
      setSaving(false);
    }
  }

  function confirmDelete(game: Game) {
    const confirmed = window.confirm(
      `确定删除「${game.title}」吗？游戏文件会一并删除，无法恢复。`,
    );
    if (confirmed) onDelete(game.id);
  }

  return (
    <div className="games-content">
      {compact ? null : (
        <header className="panel-heading">
          <h2>游戏列表</h2>
          <span className="count-badge" aria-label={`游戏数量 ${games.length}`}>
            {games.length}
          </span>
        </header>
      )}

      <div className="games-toolbar">
        <button
          type="button"
          className="new-game-button"
          onClick={onCreate}
          disabled={creating || loading}
        >
          {creating ? "正在新建…" : "＋ 新建游戏"}
        </button>
      </div>

      {loading ? (
        <div className="games-loading" role="status">
          正在加载游戏列表…
        </div>
      ) : games.length === 0 ? (
        <div className="empty-state games-empty">
          <p className="empty-title">还没有游戏</p>
          <p className="empty-hint">点击上方「新建游戏」，然后就可以开始创作。</p>
        </div>
      ) : (
        <ul className="games-list" aria-label="游戏列表">
          {games.map((game) => {
            const selected = game.id === selectedId;
            const editing = editingId === game.id;
            return (
              <li
                key={game.id}
                className={`game-item${selected ? " is-selected" : ""}`}
              >
                {editing ? (
                  <form
                    className="rename-form"
                    onSubmit={(event) => submitRename(event, game.id)}
                  >
                    <input
                      className="text-input rename-input"
                      value={draft}
                      maxLength={80}
                      aria-label="游戏标题"
                      autoFocus
                      onChange={(event) => setDraft(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Escape") cancelRename();
                      }}
                    />
                    <div className="rename-actions">
                      <button
                        type="button"
                        className="small-button"
                        onClick={cancelRename}
                        disabled={saving}
                      >
                        取消
                      </button>
                      <button
                        type="submit"
                        className="small-button rename-save"
                        disabled={saving}
                      >
                        {saving ? "保存中…" : "保存"}
                      </button>
                    </div>
                    {renameError ? (
                      <p className="form-error" role="alert">
                        {renameError}
                      </p>
                    ) : null}
                  </form>
                ) : (
                  <>
                    <button
                      type="button"
                      className="game-select"
                      onClick={() => onSelect(game.id)}
                      aria-pressed={selected}
                      title={game.title}
                    >
                      <span className="game-title">{game.title}</span>
                      {game.running ? (
                        <span className="running-badge">生成中</span>
                      ) : null}
                    </button>
                    <div className="game-actions">
                      <button
                        type="button"
                        className="icon-button"
                        onClick={() => startRename(game)}
                        aria-label={`重命名 ${game.title}`}
                        title="重命名"
                      >
                        改名
                      </button>
                      <button
                        type="button"
                        className="icon-button icon-danger"
                        onClick={() => confirmDelete(game)}
                        aria-label={`删除 ${game.title}`}
                        title="删除"
                      >
                        删除
                      </button>
                    </div>
                  </>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
