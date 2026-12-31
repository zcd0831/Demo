import { useCallback, useEffect, useState } from "react";

import { fetchAuthStatus } from "./api";
import { HomePage } from "./components/HomePage";
import { LoginPage } from "./components/LoginPage";
import { Workbench } from "./components/Workbench";

type Phase = "checking" | "login" | "home" | "workbench";
type StoredPage = "home" | "workbench";

// 会话级存储只用于刷新后恢复停留页面，是尽力而为的增强。
const PAGE_KEY = "game-agent:page";

function readStoredPage(): StoredPage | null {
  try {
    const value = window.sessionStorage.getItem(PAGE_KEY);
    return value === "home" || value === "workbench" ? value : null;
  } catch {
    // 存储被禁用或不可用时按首页处理，不影响登录保护。
    return null;
  }
}

function storePage(page: StoredPage | null): void {
  try {
    if (page) {
      window.sessionStorage.setItem(PAGE_KEY, page);
    } else {
      window.sessionStorage.removeItem(PAGE_KEY);
    }
  } catch {
    // 写不进去只是少一次刷新恢复，不影响当前导航。
  }
}

export default function App() {
  const [phase, setPhase] = useState<Phase>("checking");
  // 从首页新建游戏后，工作台必须选中这个新游戏，而不是它本地记住的旧选择。
  const [pendingGameId, setPendingGameId] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchAuthStatus()
      .then((authenticated) => {
        if (cancelled) return;
        if (!authenticated) {
          setPhase("login");
          return;
        }
        // 登录状态是前提；之后才按记录恢复上次停留的页面，记录无效时回首页。
        setPhase(readStoredPage() === "workbench" ? "workbench" : "home");
      })
      .catch(() => {
        // 拿不到登录状态时按未登录处理，绝不提前展示工作台。
        if (!cancelled) setPhase("login");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (phase === "home" || phase === "workbench") storePage(phase);
  }, [phase]);

  const showLogin = useCallback(() => {
    setPendingGameId(null);
    // 退出后重新登录必须从首页开始，不能恢复退出前的页面。
    storePage(null);
    setPhase("login");
  }, []);
  const showHome = useCallback(() => {
    setPendingGameId(null);
    setPhase("home");
  }, []);
  const showWorkbench = useCallback(() => {
    setPendingGameId(null);
    setPhase("workbench");
  }, []);
  const showNewGame = useCallback((gameId: string) => {
    setPendingGameId(gameId);
    setPhase("workbench");
  }, []);

  if (phase === "checking") {
    return (
      <div className="app-loading" role="status">
        正在检查登录状态…
      </div>
    );
  }

  if (phase === "login") {
    return <LoginPage onLoggedIn={showHome} />;
  }

  if (phase === "home") {
    return (
      <HomePage
        onGameCreated={showNewGame}
        onOpenWorkbench={showWorkbench}
        onLoggedOut={showLogin}
      />
    );
  }

  return (
    <Workbench
      onLoggedOut={showLogin}
      onHome={showHome}
      initialSelectedGameId={pendingGameId}
    />
  );
}
