import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderApp } from "../test/appHarness";
import { makeGame } from "../test/fakeBackend";

const HOME_TITLE = "用对话，做出可玩的小游戏";
const HOME_SUBTITLE = "描述你的想法，Agent 写好代码后可以直接试玩";
const HOME_PLACEHOLDER = "描述你想做的网页小游戏……";

async function openHome(
  options?: Parameters<typeof renderApp>[0],
) {
  const app = renderApp(options);
  await screen.findByPlaceholderText(HOME_PLACEHOLDER);
  return app;
}

describe("首页入口", () => {
  it("未登录只能看到登录页，登录成功后进入首页", async () => {
    const { user, backend } = renderApp({ authenticated: false });

    expect(await screen.findByLabelText("口令")).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: HOME_TITLE }),
    ).not.toBeInTheDocument();

    await user.type(screen.getByLabelText("口令"), "secret");
    await user.click(screen.getByRole("button", { name: "登录" }));

    expect(
      await screen.findByRole("heading", { name: HOME_TITLE }),
    ).toBeInTheDocument();
    expect(screen.getByText(HOME_SUBTITLE)).toBeInTheDocument();
    expect(screen.getByPlaceholderText(HOME_PLACEHOLDER)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "开始" })).toBeInTheDocument();

    // 首页不进入工作台，也不提前加载游戏列表。
    expect(
      screen.queryByRole("heading", { name: "游戏列表" }),
    ).not.toBeInTheDocument();
    expect(
      backend.requests.some((request) => request.path === "/api/games"),
    ).toBe(false);
  });

  it("提交想法后先创建游戏再发送首条消息，并进入工作台选中新游戏", async () => {
    window.localStorage.setItem("game-agent:selected-game", "old-game");
    const { user, backend } = await openHome({
      games: [makeGame("old-game", "旧游戏")],
      newGameId: "new-game",
    });

    await user.type(
      screen.getByPlaceholderText(HOME_PLACEHOLDER),
      "做一个贪吃蛇小游戏",
    );
    await user.click(screen.getByRole("button", { name: "开始" }));

    expect(
      await screen.findByRole("heading", { name: "游戏列表" }),
    ).toBeInTheDocument();

    // 请求顺序必须是先新建、后发送首条消息，且内容是用户输入的想法。
    await waitFor(() => {
      const writes = backend.requests.filter(
        (request) =>
          request.method === "POST" &&
          (request.path === "/api/games" ||
            request.path.endsWith("/messages")),
      );
      expect(writes.map((request) => request.path)).toEqual([
        "/api/games",
        "/api/games/new-game/messages",
      ]);
      expect(writes[1].body).toEqual({ content: "做一个贪吃蛇小游戏" });
    });

    // 即使本地记住了别的游戏，进入工作台后也必须选中刚创建的新游戏。
    const gamesPanel = screen.getByRole("complementary", {
      name: "游戏列表",
    });
    const newGameButton = await within(gamesPanel).findByRole("button", {
      name: /^未命名游戏/,
    });
    expect(newGameButton).toHaveAttribute("aria-pressed", "true");
    expect(
      within(gamesPanel).getByRole("button", { name: /^旧游戏/ }),
    ).toHaveAttribute("aria-pressed", "false");

    // 首条消息已经进入新游戏的运行时间线，而旧游戏没有收到它。
    const timeline = await screen.findByRole("list", {
      name: "工作过程时间线",
    });
    expect(
      within(timeline).getByText("做一个贪吃蛇小游戏"),
    ).toBeInTheDocument();
    expect(backend.state.messages).toEqual([
      { gameId: "new-game", content: "做一个贪吃蛇小游戏" },
    ]);
  });

  it("进入工作台后保留游戏列表、对话、时间线与预览入口", async () => {
    const { user } = await openHome({
      games: [makeGame("old-game", "旧游戏")],
      newGameId: "new-game",
    });

    await user.type(
      screen.getByPlaceholderText(HOME_PLACEHOLDER),
      "做一个贪吃蛇小游戏",
    );
    await user.click(screen.getByRole("button", { name: "开始" }));

    expect(
      await screen.findByRole("heading", { name: "游戏列表" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "对话" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "游戏预览" }),
    ).toBeInTheDocument();
    const gamesPanel = screen.getByRole("complementary", {
      name: "游戏列表",
    });
    expect(
      within(gamesPanel).getByRole("button", { name: /新建游戏/ }),
    ).toBeInTheDocument();
    expect(
      await within(gamesPanel).findByRole("button", {
        name: "重命名 未命名游戏",
      }),
    ).toBeInTheDocument();
    expect(
      within(gamesPanel).getByRole("button", { name: "删除 未命名游戏" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "消息输入" })).toBeEnabled();
    expect(
      screen.getByRole("region", { name: "游戏预览占位" }),
    ).toBeInTheDocument();
  });
});
