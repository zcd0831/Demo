import type { Game, TimelineEvent } from "../api";

export type RecordedRequest = {
  method: string;
  path: string;
  search: string;
  body: unknown;
};

export type FakeBackendOptions = {
  /** 初始登录状态；默认已登录，方便直接验证登录后的页面。 */
  authenticated?: boolean;
  games?: Game[];
  events?: Record<string, TimelineEvent[]>;
  /** POST /api/games 新建出的游戏 id；默认按 game-1、game-2 递增。 */
  newGameId?: string;
  /** 在返回响应前等待测试控制的 gate，用于验证请求进行中的界面状态。 */
  gate?: (request: RecordedRequest) => Promise<void> | void;
  /** 在返回响应前决定这次请求是否模拟 HTTP 失败；返回错误体后不再改内存状态。 */
  fail?: (
    request: RecordedRequest,
  ) => { status?: number; detail: string } | null | undefined;
};

export type FakeBackend = {
  fetch: typeof fetch;
  requests: RecordedRequest[];
  state: {
    authenticated: boolean;
    games: Game[];
    events: Record<string, TimelineEvent[]>;
    messages: Array<{ gameId: string; content: string }>;
  };
};

export function makeGame(
  id: string,
  title: string,
  overrides: Partial<Game> = {},
): Game {
  const timestamp = "2026-01-01T00:00:00.000Z";
  return {
    id,
    title,
    createdAt: timestamp,
    updatedAt: timestamp,
    running: false,
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function errorResponse(status: number, detail: string): Response {
  return jsonResponse({ detail }, status);
}

function readBody(init: RequestInit): unknown {
  if (typeof init.body !== "string") return undefined;
  try {
    return JSON.parse(init.body) as unknown;
  } catch {
    return init.body;
  }
}

/**
 * 在 HTTP 边界替代真实后端：维护内存里的登录状态、游戏、事件与消息记录，
 * 让测试从登录到工作台只依赖应用自己发出的请求，不需要启动 Python 进程。
 */
export function createFakeBackend(options: FakeBackendOptions = {}): FakeBackend {
  const requests: RecordedRequest[] = [];
  const state: FakeBackend["state"] = {
    authenticated: options.authenticated ?? true,
    games: [...(options.games ?? [])],
    events: { ...(options.events ?? {}) },
    messages: [],
  };
  let createdGames = 0;
  let nextRunId = 0;

  const fetchImpl = async (
    input: RequestInfo | URL,
    init: RequestInit = {},
  ): Promise<Response> => {
    const url =
      typeof input === "string"
        ? input
        : input instanceof URL
          ? input.href
          : input.url;
    const parsed = new URL(url, "http://localhost");
    const method = (init.method ?? "GET").toUpperCase();
    const body = readBody(init);
    const recorded: RecordedRequest = {
      method,
      path: parsed.pathname,
      search: parsed.search,
      body,
    };
    requests.push(recorded);
    if (options.gate) await options.gate(recorded);

    const failure = options.fail?.(recorded);
    if (failure) return errorResponse(failure.status ?? 500, failure.detail);

    const { pathname } = parsed;

    if (pathname === "/api/auth/status" && method === "GET") {
      return jsonResponse({ authenticated: state.authenticated });
    }
    if (pathname === "/api/auth/login" && method === "POST") {
      state.authenticated = true;
      return jsonResponse({ ok: true });
    }
    if (pathname === "/api/auth/logout" && method === "POST") {
      state.authenticated = false;
      return jsonResponse({ ok: true });
    }

    if (!state.authenticated) return errorResponse(401, "未登录");

    if (pathname === "/api/games" && method === "GET") {
      return jsonResponse({ games: state.games });
    }
    if (pathname === "/api/games" && method === "POST") {
      createdGames += 1;
      const game = makeGame(
        options.newGameId ?? `game-${createdGames}`,
        "未命名游戏",
      );
      state.games = [game, ...state.games];
      return jsonResponse(game, 201);
    }

    const gameMatch = /^\/api\/games\/([^/]+)(?:\/(messages|events|cancel))?$/.exec(
      pathname,
    );
    if (gameMatch) {
      const gameId = decodeURIComponent(gameMatch[1]);
      const action = gameMatch[2];
      const game = state.games.find((candidate) => candidate.id === gameId);

      if (game) {
        if (!action && method === "GET") return jsonResponse(game);
        if (!action && method === "PATCH") {
          const title =
            body && typeof body === "object" && "title" in body
              ? String((body as { title: unknown }).title)
              : game.title;
          game.title = title;
          return jsonResponse(game);
        }
        if (!action && method === "DELETE") {
          state.games = state.games.filter((candidate) => candidate.id !== gameId);
          return new Response(null, { status: 204 });
        }
        if (action === "messages" && method === "POST") {
          const content =
            body && typeof body === "object" && "content" in body
              ? String((body as { content: unknown }).content)
              : "";
          nextRunId += 1;
          const runId = `run-${nextRunId}`;
          state.messages.push({ gameId, content });
          game.running = true;
          const events = state.events[gameId] ?? [];
          const lastSeq = events.length > 0 ? events[events.length - 1].seq : 0;
          state.events[gameId] = [
            ...events,
            { seq: lastSeq + 1, type: "run.started", runId, content },
          ];
          return jsonResponse({ runId });
        }
        if (action === "events" && method === "GET") {
          const afterSeq = Number(parsed.searchParams.get("afterSeq") ?? "0");
          const events = (state.events[gameId] ?? []).filter(
            (event) => event.seq > afterSeq,
          );
          return jsonResponse({ events });
        }
        if (action === "cancel" && method === "POST") {
          return new Response(null, { status: 204 });
        }
      }
    }

    return errorResponse(404, "游戏不存在");
  };

  // 应用只通过 fetch(url, init) 调用；这里的实现只覆盖这条路径。
  return {
    fetch: fetchImpl as typeof fetch,
    requests,
    state,
  };
}
