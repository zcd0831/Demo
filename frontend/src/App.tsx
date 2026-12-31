import { useCallback, useEffect, useState } from "react";

import { fetchAuthStatus } from "./api";
import { HomePage } from "./components/HomePage";
import { LoginPage } from "./components/LoginPage";
import { Workbench } from "./components/Workbench";

type Phase = "checking" | "login" | "home" | "workbench";

export default function App() {
  const [phase, setPhase] = useState<Phase>("checking");
  // 从首页新建游戏后，工作台必须选中这个新游戏，而不是它本地记住的旧选择。
  const [pendingGameId, setPendingGameId] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchAuthStatus()
      .then((authenticated) => {
        // 登录后从首页开始；工作台只能通过首页提交或后续的导航入口进入。
        if (!cancelled) setPhase(authenticated ? "home" : "login");
      })
      .catch(() => {
        // 拿不到登录状态时按未登录处理，绝不提前展示工作台。
        if (!cancelled) setPhase("login");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const showLogin = useCallback(() => {
    setPendingGameId(null);
    setPhase("login");
  }, []);
  const showHome = useCallback(() => {
    setPendingGameId(null);
    setPhase("home");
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
    return <HomePage onGameCreated={showNewGame} />;
  }

  return (
    <Workbench
      onLoggedOut={showLogin}
      initialSelectedGameId={pendingGameId}
    />
  );
}
