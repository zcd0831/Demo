import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";

import App from "../App";
import { createFakeBackend, type FakeBackendOptions } from "./fakeBackend";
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
