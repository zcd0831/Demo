import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  HOME_PLACEHOLDER,
  HOME_TITLE,
  openHome,
  renderApp,
} from "../test/appHarness";
import { makeGame } from "../test/fakeBackend";

describe("首页导航", () => {
  it("“我的”菜单包含工作台与退出登录，点击外部或按 Escape 关闭", async () => {
    const { user } = await openHome();

    const trigger = screen.getByRole("button", { name: "我的" });
    expect(trigger).toHaveAttribute("aria-expanded", "false");

    await user.click(trigger);
    const menu = await screen.findByRole("menu", { name: "我的" });
    expect(
      within(menu).getByRole("menuitem", { name: "工作台" }),
    ).toBeInTheDocument();
    expect(
      within(menu).getByRole("menuitem", { name: "退出登录" }),
    ).toBeInTheDocument();
    expect(trigger).toHaveAttribute("aria-expanded", "true");

    await user.click(screen.getByRole("heading", { name: HOME_TITLE }));
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(trigger).toHaveAttribute("aria-expanded", "false");

    await user.click(trigger);
    expect(await screen.findByRole("menu")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it("“我的”菜单可以只用键盘打开、移动并选择工作台", async () => {
    const { user } = await openHome();

    const trigger = screen.getByRole("button", { name: "我的" });
    trigger.focus();
    await user.keyboard("{Enter}");

    const menu = await screen.findByRole("menu", { name: "我的" });
    const workbenchItem = within(menu).getByRole("menuitem", {
      name: "工作台",
    });
    const logoutItem = within(menu).getByRole("menuitem", {
      name: "退出登录",
    });
    expect(workbenchItem).toHaveFocus();

    await user.keyboard("{ArrowDown}");
    expect(logoutItem).toHaveFocus();
    await user.keyboard("{ArrowUp}");
    expect(workbenchItem).toHaveFocus();

    await user.keyboard("{Enter}");
    expect(
      await screen.findByRole("heading", { name: "游戏列表" }),
    ).toBeInTheDocument();
  });

  it("通过“我的”进入工作台沿用上次选中的游戏，顶栏不新增“我的”", async () => {
    window.localStorage.setItem("game-agent:selected-game", "game-2");
    const { user } = await openHome({
      games: [
        makeGame("game-1", "第一个游戏"),
        makeGame("game-2", "第二个游戏"),
      ],
    });

    await user.click(screen.getByRole("button", { name: "我的" }));
    await user.click(screen.getByRole("menuitem", { name: "工作台" }));

    const gamesPanel = await screen.findByRole("complementary", {
      name: "游戏列表",
    });
    const restored = await within(gamesPanel).findByRole("button", {
      name: /^第二个游戏/,
    });
    expect(restored).toHaveAttribute("aria-pressed", "true");
    expect(
      within(gamesPanel).getByRole("button", { name: /^第一个游戏/ }),
    ).toHaveAttribute("aria-pressed", "false");

    expect(
      screen.queryByRole("button", { name: "我的" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "退出登录" }),
    ).toBeInTheDocument();
  });

  it("工作台品牌可以返回首页，且保留原有的退出登录按钮", async () => {
    const { user } = await openHome({
      games: [makeGame("game-1", "旧游戏")],
    });

    await user.click(screen.getByRole("button", { name: "我的" }));
    await user.click(screen.getByRole("menuitem", { name: "工作台" }));
    await screen.findByRole("heading", { name: "游戏列表" });

    expect(screen.getByRole("button", { name: "退出登录" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /小游戏工坊/ }));

    expect(
      await screen.findByRole("heading", { name: HOME_TITLE }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "我的" })).toBeInTheDocument();
  });

  it("首页“我的”里的退出登录回到登录页，重新登录后从首页开始", async () => {
    const { user, backend } = await openHome();

    await user.click(screen.getByRole("button", { name: "我的" }));
    await user.click(screen.getByRole("menuitem", { name: "退出登录" }));
    expect(await screen.findByLabelText("口令")).toBeInTheDocument();
    expect(
      backend.requests.some(
        (request) =>
          request.method === "POST" && request.path === "/api/auth/logout",
      ),
    ).toBe(true);

    await user.type(screen.getByLabelText("口令"), "secret");
    await user.click(screen.getByRole("button", { name: "登录" }));
    expect(
      await screen.findByRole("heading", { name: HOME_TITLE }),
    ).toBeInTheDocument();
    expect(screen.getByPlaceholderText(HOME_PLACEHOLDER)).toBeInTheDocument();
  });

  it("退出工作台会清除停留页面记录，重新登录后从首页开始", async () => {
    const { user } = await openHome({
      games: [makeGame("game-1", "旧游戏")],
    });

    await user.click(screen.getByRole("button", { name: "我的" }));
    await user.click(screen.getByRole("menuitem", { name: "工作台" }));
    await screen.findByRole("heading", { name: "游戏列表" });

    await user.click(screen.getByRole("button", { name: "退出登录" }));
    expect(await screen.findByLabelText("口令")).toBeInTheDocument();

    await user.type(screen.getByLabelText("口令"), "secret");
    await user.click(screen.getByRole("button", { name: "登录" }));
    expect(
      await screen.findByRole("heading", { name: HOME_TITLE }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "游戏列表" }),
    ).not.toBeInTheDocument();
  });

  it("刷新后留在原来的页面，并恢复工作台上次选中的游戏", async () => {
    const games = [
      makeGame("game-1", "第一个游戏"),
      makeGame("game-2", "第二个游戏"),
    ];
    window.localStorage.setItem("game-agent:selected-game", "game-2");

    // 首页刷新仍留在首页。
    const home = renderApp({ games });
    expect(
      await screen.findByRole("heading", { name: HOME_TITLE }),
    ).toBeInTheDocument();
    home.unmount();

    const homeReloaded = renderApp({ games });
    expect(
      await screen.findByRole("heading", { name: HOME_TITLE }),
    ).toBeInTheDocument();
    await homeReloaded.user.click(screen.getByRole("button", { name: "我的" }));
    await homeReloaded.user.click(
      screen.getByRole("menuitem", { name: "工作台" }),
    );
    await screen.findByRole("heading", { name: "游戏列表" });
    homeReloaded.unmount();

    // 工作台刷新仍留在工作台，并恢复上次选中的游戏。
    renderApp({ games });
    const gamesPanel = await screen.findByRole("complementary", {
      name: "游戏列表",
    });
    expect(
      await within(gamesPanel).findByRole("button", { name: /^第二个游戏/ }),
    ).toHaveAttribute("aria-pressed", "true");
    expect(
      screen.queryByRole("heading", { name: HOME_TITLE }),
    ).not.toBeInTheDocument();
  });

  it("停留页面记录不能绕过登录保护，重新登录总是从首页开始", async () => {
    const games = [makeGame("game-1", "旧游戏")];
    const first = await openHome({ games });
    await first.user.click(screen.getByRole("button", { name: "我的" }));
    await first.user.click(screen.getByRole("menuitem", { name: "工作台" }));
    await screen.findByRole("heading", { name: "游戏列表" });
    first.unmount();

    // 模拟刷新后登录已失效：即使记录里还停在工作台，也只能看到登录页。
    const loggedOut = renderApp({ authenticated: false, games });
    expect(await screen.findByLabelText("口令")).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "游戏列表" }),
    ).not.toBeInTheDocument();

    await loggedOut.user.type(screen.getByLabelText("口令"), "secret");
    await loggedOut.user.click(screen.getByRole("button", { name: "登录" }));
    expect(
      await screen.findByRole("heading", { name: HOME_TITLE }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "游戏列表" }),
    ).not.toBeInTheDocument();
  });

  it("会话级存储不可用时按首页处理，且不影响登录与导航", async () => {
    const storageSpy = vi
      .spyOn(window, "sessionStorage", "get")
      .mockImplementation(() => {
        throw new Error("sessionStorage 不可用");
      });
    try {
      // 未登录仍然只能看到登录页；存储不可用不会绕过登录保护。
      const login = renderApp({ authenticated: false });
      expect(await screen.findByLabelText("口令")).toBeInTheDocument();
      expect(
        screen.queryByRole("heading", { name: HOME_TITLE }),
      ).not.toBeInTheDocument();
      login.unmount();

      // 已登录按首页处理，并且导航到工作台仍然可用。
      const home = renderApp({ games: [makeGame("game-1", "旧游戏")] });
      expect(
        await screen.findByRole("heading", { name: HOME_TITLE }),
      ).toBeInTheDocument();
      await home.user.click(screen.getByRole("button", { name: "我的" }));
      await home.user.click(screen.getByRole("menuitem", { name: "工作台" }));
      expect(
        await screen.findByRole("heading", { name: "游戏列表" }),
      ).toBeInTheDocument();
      home.unmount();

      // 无法记录停留页面时，刷新回到首页。
      renderApp({ games: [makeGame("game-1", "旧游戏")] });
      expect(
        await screen.findByRole("heading", { name: HOME_TITLE }),
      ).toBeInTheDocument();
      expect(
        screen.queryByRole("heading", { name: "游戏列表" }),
      ).not.toBeInTheDocument();
    } finally {
      storageSpy.mockRestore();
    }
  });

  it("本地存储不可用时工作台仍可使用，选中游戏不会导致报错", async () => {
    const storageSpy = vi
      .spyOn(window, "localStorage", "get")
      .mockImplementation(() => {
        throw new Error("localStorage 不可用");
      });
    try {
      const { user } = await openHome({
        games: [
          makeGame("game-1", "第一个游戏"),
          makeGame("game-2", "第二个游戏"),
        ],
      });
      await user.click(screen.getByRole("button", { name: "我的" }));
      await user.click(screen.getByRole("menuitem", { name: "工作台" }));

      const gamesPanel = await screen.findByRole("complementary", {
        name: "游戏列表",
      });
      const second = await within(gamesPanel).findByRole("button", {
        name: /^第二个游戏/,
      });
      await user.click(second);
      expect(second).toHaveAttribute("aria-pressed", "true");
    } finally {
      storageSpy.mockRestore();
    }
  });

  it("刷新恢复工作台时游戏列表加载失败会回到首页，未登录仍只看到登录页", async () => {
    const games = [makeGame("game-1", "旧游戏")];
    const first = await openHome({ games });
    await first.user.click(screen.getByRole("button", { name: "我的" }));
    await first.user.click(screen.getByRole("menuitem", { name: "工作台" }));
    await screen.findByRole("heading", { name: "游戏列表" });
    first.unmount();

    // 刷新恢复工作台，但游戏列表请求失败：落到首页，不展示工作台内容。
    const failing = renderApp({
      games,
      fail: (request) =>
        request.method === "GET" && request.path === "/api/games"
          ? { status: 500, detail: "无法加载游戏列表" }
          : undefined,
    });
    expect(
      await screen.findByRole("heading", { name: HOME_TITLE }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "游戏列表" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("complementary", { name: "游戏列表" }),
    ).not.toBeInTheDocument();
    failing.unmount();

    // 登录已失效时，即使记录里停在工作台、列表也失败，也只能看到登录页。
    renderApp({
      authenticated: false,
      games,
      fail: (request) =>
        request.method === "GET" && request.path === "/api/games"
          ? { status: 401, detail: "未登录" }
          : undefined,
    });
    expect(await screen.findByLabelText("口令")).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: HOME_TITLE }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "游戏列表" }),
    ).not.toBeInTheDocument();
  });

  it("通过“我的”进入工作台时游戏列表加载失败也会回到首页", async () => {
    const { user } = await openHome({
      games: [makeGame("game-1", "旧游戏")],
      fail: (request) =>
        request.method === "GET" && request.path === "/api/games"
          ? { status: 500, detail: "无法加载游戏列表" }
          : undefined,
    });

    await user.click(screen.getByRole("button", { name: "我的" }));
    await user.click(screen.getByRole("menuitem", { name: "工作台" }));

    expect(
      await screen.findByRole("heading", { name: HOME_TITLE }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "游戏列表" }),
    ).not.toBeInTheDocument();
  });

  it("停留页面记录的值非法时回到首页", async () => {
    const games = [makeGame("game-1", "旧游戏")];
    const first = await openHome({ games });
    await first.user.click(screen.getByRole("button", { name: "我的" }));
    await first.user.click(screen.getByRole("menuitem", { name: "工作台" }));
    await screen.findByRole("heading", { name: "游戏列表" });
    first.unmount();

    const keys = Array.from(
      { length: window.sessionStorage.length },
      (_, index) => window.sessionStorage.key(index),
    ).filter((key): key is string => key !== null);
    for (const key of keys) {
      window.sessionStorage.setItem(key, "不认识的页面");
    }

    renderApp({ games });
    expect(
      await screen.findByRole("heading", { name: HOME_TITLE }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "游戏列表" }),
    ).not.toBeInTheDocument();
  });
});
