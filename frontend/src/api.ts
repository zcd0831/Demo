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

export async function fetchGame(id: string): Promise<Game> {
  const response = await fetch(`/api/games/${encodeURIComponent(id)}`, {
    credentials: "same-origin",
  });
  return readGame(response, "无法获取游戏信息");
}

/** 按 seq 升序返回 seq 大于 afterSeq 的持久化事件，用于首屏回放。 */
export async function fetchEvents(
  gameId: string,
  afterSeq = 0,
): Promise<TimelineEvent[]> {
  const response = await fetch(
    `/api/games/${encodeURIComponent(gameId)}/events?afterSeq=${Math.max(0, Math.floor(afterSeq))}`,
    { credentials: "same-origin" },
  );
  if (!response.ok) {
    throw new Error(await errorMessage(response, "无法加载事件历史"));
  }
  const body = (await response.json()) as { events?: unknown };
  if (!Array.isArray(body.events)) return [];
  return (body.events as TimelineEvent[])
    .filter((event) => event && typeof event.seq === "number")
    .sort((left, right) => left.seq - right.seq);
}

/** 一次 run 的时间线事件；字段由后端事件协议定义。 */
export type TimelineEvent = {
  seq: number;
  type: string;
  runId?: string;
  /** run.started：本轮用户消息。 */
  content?: string;
  /**
   * run.started：本轮开始时间；tool.progress：该调用首个参数分片的开始时间
   * （均为 epoch 毫秒）；旧事件可能没有。
   */
  startedAt?: number;
  /** assistant.delta：旁白文本增量；reasoning.delta：思考内容增量。 */
  text?: string;
  /** tool.started / tool.finished / tool.progress：工具调用标识与名称。 */
  callId?: string;
  name?: string;
  args?: unknown;
  ok?: boolean;
  result?: string;
  error?: string;
  durationMs?: number;
  /** tool.progress：已累积的参数大小（字符数）与该调用已耗时（毫秒）。 */
  argsChars?: number;
  elapsedMs?: number;
  /** file.changed：变更路径与摘要。 */
  path?: string;
  summary?: string;
  /** context.summarized：被压缩的旧消息数与摘要长度。 */
  compressedMessages?: number;
  summaryLength?: number;
};

export async function sendMessage(
  gameId: string,
  content: string,
): Promise<string> {
  const response = await fetch(`/api/games/${encodeURIComponent(gameId)}/messages`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content }),
    credentials: "same-origin",
  });
  if (!response.ok) throw new Error(await errorMessage(response, "发送失败，请稍后重试"));
  const body = (await response.json()) as { runId?: unknown };
  if (typeof body.runId !== "string" || body.runId.length === 0) {
    throw new Error("后端没有返回运行标识");
  }
  return body.runId;
}

/** 请求停止当前 run；该请求是幂等的，run 刚好结束时也视为成功。 */
export async function cancelRun(gameId: string): Promise<void> {
  const response = await fetch(`/api/games/${encodeURIComponent(gameId)}/cancel`, {
    method: "POST",
    credentials: "same-origin",
  });
  if (!response.ok) {
    throw new Error(await errorMessage(response, "停止失败，请稍后重试"));
  }
}
