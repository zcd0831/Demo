import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderApp } from "../test/appHarness";
import { makeGame } from "../test/fakeBackend";

const HOME_TITLE = "用对话，做出可玩的小游戏";
const HOME_PLACEHOLDER = "描述你想做的网页小游戏……";
const IDEA = "做一个贪吃蛇小游戏";

async function openHome(options?: Parameters<typeof renderApp>[0]) {
  const app = renderApp(options);
  const input = await screen.findByPlaceholderText(HOME_PLACEHOLDER);
  return { ...app, input };
}

function gameMutations(
  requests: Array<{ method: string; path: string }>,
): string[] {
  return requests
    .filter(
      (request) =>
        request.method !== "GET" && request.path !== "/api/auth/status",
    )
    .map((request) => `${request.method} ${request.path}`);
}

function expectStayedOnHome(input: HTMLElement) {
  expect(screen.getByRole("heading", { name: HOME_TITLE })).toBeInTheDocument();
  expect(
    screen.queryByRole("heading", { name: "游戏列表" }),
  ).not.toBeInTheDocument();
  expect(input).toHaveValue(IDEA);
  expect(screen.getByRole("button", { name: "开始" })).toBeEnabled();
}

describe("首页失败恢复", () => {
  it("新建游戏失败时留在首页、保留输入并显示可读中文错误", async () => {
    let failing = true;
    const { user, backend, input } = await openHome({
      fail: (request) =>
        failing &&
        request.method === "POST" &&
        request.path === "/api/games"
          ? { status: 500, detail: "新建游戏失败，请稍后重试" }
          : undefined,
    });

    await user.type(input, IDEA);
    await user.click(screen.getByRole("button", { name: "开始" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("新建游戏失败，请稍后重试");

    // 新建失败后不再尝试发送首条消息，也不删除不存在的游戏。
    expect(gameMutations(backend.requests)).toEqual(["POST /api/games"]);
    expect(backend.state.games).toEqual([]);
    expect(backend.state.messages).toEqual([]);
    expectStayedOnHome(input);

    // 直接重试即可成功，输入仍是用户原来写的内容。
    failing = false;
    await user.click(screen.getByRole("button", { name: "开始" }));
    expect(
      await screen.findByRole("heading", { name: "游戏列表" }),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(backend.state.messages).toEqual([
        { gameId: "game-1", content: IDEA },
      ]);
    });
  });

  it("首条消息发送失败时清理刚创建的空游戏，留在首页并保留输入", async () => {
    const { user, backend, input } = await openHome({
      games: [makeGame("old-game", "旧游戏")],
      newGameId: "new-game",
      fail: (request) =>
        request.method === "POST" &&
        request.path === "/api/games/new-game/messages"
          ? { status: 500, detail: "模型服务暂时不可用，请稍后重试" }
          : undefined,
    });

    await user.type(input, IDEA);
    await user.click(screen.getByRole("button", { name: "开始" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("模型服务暂时不可用，请稍后重试");

    await waitFor(() => {
      expect(gameMutations(backend.requests)).toEqual([
        "POST /api/games",
        "POST /api/games/new-game/messages",
        "DELETE /api/games/new-game",
      ]);
    });

    // 空游戏已经被清理，原有游戏与消息记录不受影响。
    expect(backend.state.games.map((game) => game.id)).toEqual(["old-game"]);
    expect(backend.state.messages).toEqual([]);
    expectStayedOnHome(input);
  });

  it("清理请求也失败时保留发送错误并说明空游戏可能留在工作台列表", async () => {
    const { user, backend, input } = await openHome({
      newGameId: "new-game",
      fail: (request) => {
        if (
          request.method === "POST" &&
          request.path === "/api/games/new-game/messages"
        ) {
          return { status: 500, detail: "模型服务暂时不可用，请稍后重试" };
        }
        if (
          request.method === "DELETE" &&
          request.path === "/api/games/new-game"
        ) {
          return { status: 500, detail: "删除失败，请稍后重试" };
        }
        return undefined;
      },
    });

    await user.type(input, IDEA);
    await user.click(screen.getByRole("button", { name: "开始" }));

    const alert = await screen.findByRole("alert");
    // 发送错误不能被清理错误覆盖，同时必须告诉用户空游戏可能还在。
    expect(alert).toHaveTextContent("模型服务暂时不可用，请稍后重试");
    expect(alert).toHaveTextContent("空游戏可能仍然留在工作台列表中");

    await waitFor(() => {
      expect(gameMutations(backend.requests)).toEqual([
        "POST /api/games",
        "POST /api/games/new-game/messages",
        "DELETE /api/games/new-game",
      ]);
    });

    // 清理失败时空游戏确实还留在工作台列表里，应用也不应假装进入工作台。
    expect(backend.state.games.map((game) => game.id)).toEqual(["new-game"]);
    expectStayedOnHome(input);
  });

  it("清理成功后重试不会在工作台留下先前的空游戏", async () => {
    let failSend = true;
    const { user, backend, input } = await openHome({
      fail: (request) =>
        failSend &&
        request.method === "POST" &&
        request.path.endsWith("/messages")
          ? { status: 500, detail: "模型服务暂时不可用，请稍后重试" }
          : undefined,
    });

    await user.type(input, IDEA);
    await user.click(screen.getByRole("button", { name: "开始" }));
    await screen.findByRole("alert");
    await waitFor(() => {
      expect(backend.state.games).toEqual([]);
    });
    expect(gameMutations(backend.requests)).toEqual([
      "POST /api/games",
      "POST /api/games/game-1/messages",
      "DELETE /api/games/game-1",
    ]);

    // 输入还在，重试成功后进入工作台，列表里只有新游戏。
    failSend = false;
    await user.click(screen.getByRole("button", { name: "开始" }));
    expect(
      await screen.findByRole("heading", { name: "游戏列表" }),
    ).toBeInTheDocument();

    await waitFor(() => {
      expect(backend.state.games.map((game) => game.id)).toEqual(["game-2"]);
      expect(backend.state.messages).toEqual([
        { gameId: "game-2", content: IDEA },
      ]);
    });
    const gamesPanel = screen.getByRole("complementary", {
      name: "游戏列表",
    });
    const newGameButtons = await within(gamesPanel).findAllByRole("button", {
      name: /^未命名游戏/,
    });
    expect(newGameButtons).toHaveLength(1);
    expect(newGameButtons[0]).toHaveAttribute("aria-pressed", "true");
  });
});
