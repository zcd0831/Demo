import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";

import App from "../App";
import type { TimelineEvent } from "../api";
import {
  createFakeBackend,
  makeGame,
  type FakeBackendOptions,
} from "./fakeBackend";
import { FakeEventSource } from "./fakeEventSource";

/** 首页可见文案与入口，多个 App 级测试共用。 */
export const HOME_TITLE = "用对话，做出可玩的小游戏";
export const HOME_SUBTITLE = "描述你的想法，Agent 写好代码后可以直接试玩";
export const HOME_PLACEHOLDER = "描述你想做的网页小游戏……";

/**
 * 唯一的应用级测试入口：把整个 App 渲染进 jsdom，只在 HTTP（fetch）与
 * 事件流（EventSource）边界换成内存实现，登录、页面切换、本地存储都走真实代码。
 */
export function renderApp(options: FakeBackendOptions = {}) {
  const backend = createFakeBackend(options);
  vi.stubGlobal("fetch", backend.fetch);
  vi.stubGlobal("EventSource", FakeEventSource);
  const user = userEvent.setup();
  const view = render(<App />);
  return { backend, user, ...view };
}

/** 渲染应用并等到首页输入框与标题都出现，返回应用与首页输入框。 */
export async function openHome(options: FakeBackendOptions = {}) {
  const app = renderApp(options);
  const input = await screen.findByPlaceholderText(HOME_PLACEHOLDER);
  await screen.findByRole("heading", { name: HOME_TITLE });
  return { ...app, input };
}

/** 进入工作台并等到游戏列表面板出现，返回应用与游戏列表面板。 */
export async function openWorkbench(options: FakeBackendOptions = {}) {
  const app = await openHome(options);
  await app.user.click(screen.getByRole("button", { name: "我的" }));
  await app.user.click(screen.getByRole("menuitem", { name: "工作台" }));
  const gamesPanel = await screen.findByRole("complementary", {
    name: "游戏列表",
  });
  return { ...app, gamesPanel };
}

/** 工作台时间线列表，多个时间线渲染测试共用。 */
export function timeline() {
  return screen.getByRole("list", { name: "工作过程时间线" });
}

/** 按游戏 id 找到事件流连接，用于在测试里推送实时 SSE 事件。 */
export function streamFor(gameId: string): FakeEventSource {
  const stream = FakeEventSource.instances.find((candidate) =>
    candidate.url.includes(`/api/games/${encodeURIComponent(gameId)}/stream`),
  );
  if (!stream) throw new Error(`没有找到 ${gameId} 的事件流`);
  return stream;
}

/**
 * 单游戏场景的假后端初始状态。第二个参数兼容两种既有调用方式：
 * `gameWith(events, running, options)` 与 `gameWith(events, options)`。
 */
export function gameWith(
  events: TimelineEvent[],
  runningOrOptions: boolean | FakeBackendOptions = false,
  maybeOptions: FakeBackendOptions = {},
): FakeBackendOptions {
  const running = typeof runningOrOptions === "boolean" ? runningOrOptions : false;
  const options =
    typeof runningOrOptions === "boolean" ? maybeOptions : runningOrOptions;
  return {
    games: [makeGame("game-1", "测试游戏", { running })],
    events: { "game-1": events },
    ...options,
  };
}
