import { useCallback, useEffect, useState } from "react";

import { fetchAuthStatus } from "./api";
import { LoginPage } from "./components/LoginPage";
import { Workbench } from "./components/Workbench";

type Phase = "checking" | "login" | "workbench";

export default function App() {
  const [phase, setPhase] = useState<Phase>("checking");

  useEffect(() => {
    let cancelled = false;
    fetchAuthStatus()
      .then((authenticated) => {
        if (!cancelled) setPhase(authenticated ? "workbench" : "login");
      })
      .catch(() => {
        // 拿不到登录状态时按未登录处理，绝不提前展示工作台。
        if (!cancelled) setPhase("login");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const showLogin = useCallback(() => setPhase("login"), []);
  const showWorkbench = useCallback(() => setPhase("workbench"), []);

  if (phase === "checking") {
    return (
      <div className="app-loading" role="status">
        正在检查登录状态…
      </div>
    );
  }

  if (phase === "login") {
    return <LoginPage onLoggedIn={showWorkbench} />;
  }

  return <Workbench onLoggedOut={showLogin} />;
}
