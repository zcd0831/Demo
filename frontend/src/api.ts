/** 后端 HTTP API 的最小客户端。所有请求都走同源，cookie 自动携带。 */

async function errorMessage(response: Response, fallback: string): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (body && typeof body === "object" && "detail" in body) {
      const detail = (body as { detail: unknown }).detail;
      if (typeof detail === "string" && detail.length > 0) return detail;
    }
  } catch {
    // 响应不是 JSON 时使用调用方给的兜底文案。
  }
  return fallback;
}

export async function fetchAuthStatus(): Promise<boolean> {
  const response = await fetch("/api/auth/status", { credentials: "same-origin" });
  if (!response.ok) throw new Error("无法获取登录状态");
  const body = (await response.json()) as { authenticated?: unknown };
  return body.authenticated === true;
}

export async function login(password: string): Promise<void> {
  const response = await fetch("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password }),
    credentials: "same-origin",
  });
  if (response.status === 401) throw new Error("口令不正确，请重试");
  if (!response.ok) throw new Error(await errorMessage(response, "登录失败，请稍后重试"));
}

export async function logout(): Promise<void> {
  const response = await fetch("/api/auth/logout", {
    method: "POST",
    credentials: "same-origin",
  });
  // 会话可能已经过期：401 也视为已退出。
  if (!response.ok && response.status !== 401) {
    throw new Error(await errorMessage(response, "退出失败，请稍后重试"));
  }
}

/** 游戏元数据；running 表示当前是否有运行中的生成任务。 */
export type Game = {
  id: string;
  title: string;
  createdAt: string;
  updatedAt: string;
  running: boolean;
};

async function readGame(response: Response, fallback: string): Promise<Game> {
  if (!response.ok) throw new Error(await errorMessage(response, fallback));
  return (await response.json()) as Game;
}

export async function fetchGames(): Promise<Game[]> {
  const response = await fetch("/api/games", { credentials: "same-origin" });
  if (!response.ok) throw new Error(await errorMessage(response, "无法加载游戏列表"));
  const body = (await response.json()) as { games?: unknown };
  return Array.isArray(body.games) ? (body.games as Game[]) : [];
}

export async function createGame(): Promise<Game> {
  const response = await fetch("/api/games", {
    method: "POST",
    credentials: "same-origin",
  });
  return readGame(response, "新建游戏失败，请稍后重试");
}

export async function renameGame(id: string, title: string): Promise<Game> {
  const response = await fetch(`/api/games/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
    credentials: "same-origin",
  });
  return readGame(response, "改名失败，请稍后重试");
}

export async function deleteGame(id: string): Promise<void> {
  const response = await fetch(`/api/games/${encodeURIComponent(id)}`, {
    method: "DELETE",
    credentials: "same-origin",
  });
  if (!response.ok) throw new Error(await errorMessage(response, "删除失败，请稍后重试"));
}
