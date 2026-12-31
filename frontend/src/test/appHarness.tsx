import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";

import App from "../App";
import { createFakeBackend, type FakeBackendOptions } from "./fakeBackend";
import { FakeEventSource } from "./fakeEventSource";

/**
 * 唯一的应用级测试入口：把整个 App 渲染进 jsdom，只在 HTTP（fetch）与
 * 事件流（EventSource）边界换成内存实现，登录、页面切换、本地存储都走真实代码。
 */
export function renderApp(options: FakeBackendOptions = {}) {
  const backend = createFakeBackend(options);
  FakeEventSource.reset();
  vi.stubGlobal("fetch", backend.fetch);
  vi.stubGlobal("EventSource", FakeEventSource);
  const user = userEvent.setup();
  const view = render(<App />);
  return { backend, user, ...view };
}
