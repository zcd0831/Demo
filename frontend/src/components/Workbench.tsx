import { useState } from "react";

import { logout } from "../api";
import { ChatPanel } from "./ChatPanel";
import { GameListPanel } from "./GameListPanel";
import { PreviewPanel } from "./PreviewPanel";

type Props = {
  onLoggedOut: () => void;
};

export function Workbench({ onLoggedOut }: Props) {
  const [busy, setBusy] = useState(false);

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

  return (
    <div className="workbench">
      <header className="topbar">
        <div className="brand" aria-label="小游戏工坊 / Game Agent">
          <span className="brand-name">小游戏工坊</span>
          <span className="brand-sub">/ Game Agent</span>
        </div>

        <details className="mobile-games">
          <summary>游戏列表</summary>
          <div className="mobile-games-menu">
            <GameListPanel compact />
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

      <main className="workspace">
        <aside className="panel games-panel" aria-label="游戏列表">
          <GameListPanel />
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
