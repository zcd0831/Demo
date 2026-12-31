import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderApp } from "../test/appHarness";

const HOME_PLACEHOLDER = "描述你想做的网页小游戏……";
const EXAMPLE_PROMPTS = [
  "做一个贪吃蛇小游戏",
  "做一个打砖块小游戏",
  "做一个接星星的小游戏",
  "做一个像素风跳跃小游戏",
];

async function openHome(options?: Parameters<typeof renderApp>[0]) {
  const app = renderApp(options);
  const input = await screen.findByPlaceholderText(HOME_PLACEHOLDER);
  return { ...app, input };
}

describe("首页输入体验", () => {
  it("四个示例提示词只替换输入内容并聚焦，不直接创建游戏", async () => {
    const { user, backend, input } = await openHome();

    await user.type(input, "旧的想法");
    for (const prompt of EXAMPLE_PROMPTS) {
      const button = screen.getByRole("button", { name: prompt });
      await user.click(button);
      expect(input).toHaveValue(prompt);
      expect(input).toHaveFocus();
    }

    expect(input).toHaveValue("做一个像素风跳跃小游戏");
    // 点击示例只是填入，不应发出任何游戏相关请求。
    expect(backend.requests.some((request) => request.path === "/api/games")).toBe(
      false,
    );
  });

  it("按 Enter 提交，按 Shift+Enter 换行", async () => {
    const { user, backend, input } = await openHome({ newGameId: "new-game" });

    await user.type(input, "第一行");
    await user.keyboard("{Shift>}{Enter}{/Shift}");
    expect(input).toHaveValue("第一行\n");
    expect(input).toHaveFocus();
    expect(
      backend.requests.some((request) => request.method === "POST"),
    ).toBe(false);

    await user.type(input, "第二行");
    await user.keyboard("{Enter}");

    expect(
      await screen.findByRole("heading", { name: "游戏列表" }),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(backend.state.messages).toEqual([
        { gameId: "new-game", content: "第一行\n第二行" },
      ]);
    });
  });

  it("输入法组词时按 Enter 不会误提交", async () => {
    const { user, backend, input } = await openHome({ newGameId: "new-game" });

    await user.type(input, "贪吃蛇");
    fireEvent.keyDown(input, { key: "Enter", isComposing: true });

    await waitFor(() => {
      expect(backend.requests.some((request) => request.method === "POST")).toBe(
        false,
      );
    });
    expect(
      screen.queryByRole("heading", { name: "游戏列表" }),
    ).not.toBeInTheDocument();
    expect(input).toHaveValue("贪吃蛇");

    // 组词结束后再按 Enter 才正常提交。
    fireEvent.compositionEnd(input);
    await user.keyboard("{Enter}");
    expect(
      await screen.findByRole("heading", { name: "游戏列表" }),
    ).toBeInTheDocument();
    expect(backend.state.messages).toEqual([
      { gameId: "new-game", content: "贪吃蛇" },
    ]);
  });

  it("输入为空或只有空白时开始按钮不可用，也不能回车提交", async () => {
    const { user, backend, input } = await openHome();
    const startButton = screen.getByRole("button", { name: "开始" });

    expect(input).toHaveValue("");
    expect(startButton).toBeDisabled();

    await user.type(input, "   ");
    expect(startButton).toBeDisabled();

    await user.keyboard("{Enter}");
    await waitFor(() => {
      expect(backend.requests.some((request) => request.method === "POST")).toBe(
        false,
      );
    });
    expect(
      screen.queryByRole("heading", { name: "游戏列表" }),
    ).not.toBeInTheDocument();

    await user.clear(input);
    expect(startButton).toBeDisabled();

    await user.type(input, "  做一个贪吃蛇小游戏  ");
    expect(startButton).toBeEnabled();
  });

  it("提交中显示创建中…并锁定输入与按钮，无法重复提交", async () => {
    let releaseCreate!: () => void;
    const createGate = new Promise<void>((resolve) => {
      releaseCreate = resolve;
    });
    let releaseSend!: () => void;
    const sendGate = new Promise<void>((resolve) => {
      releaseSend = resolve;
    });
    const { user, backend, input } = await openHome({
      newGameId: "new-game",
      gate: async (request) => {
        if (request.method !== "POST") return;
        if (request.path === "/api/games") await createGate;
        else if (request.path.endsWith("/messages")) await sendGate;
      },
    });

    await user.type(input, "做一个贪吃蛇小游戏");
    await user.click(screen.getByRole("button", { name: "开始" }));

    const creatingButton = await screen.findByRole("button", {
      name: "创建中…",
    });
    expect(creatingButton).toBeDisabled();
    expect(input).toBeDisabled();
    expect(
      screen.getByRole("button", { name: EXAMPLE_PROMPTS[0] }),
    ).toBeDisabled();

    // 提交进行中再次回车或点击都不能重复创建。
    fireEvent.keyDown(input, { key: "Enter" });
    fireEvent.click(creatingButton);
    await waitFor(() => {
      expect(
        backend.requests.filter(
          (request) =>
            request.method === "POST" && request.path === "/api/games",
        ),
      ).toHaveLength(1);
    });
    expect(
      screen.queryByRole("heading", { name: "游戏列表" }),
    ).not.toBeInTheDocument();

    releaseCreate();
    await waitFor(() => {
      expect(
        backend.requests.some((request) =>
          request.path.endsWith("/messages"),
        ),
      ).toBe(true);
    });
    expect(backend.state.games).toHaveLength(1);
    // 首条消息还在发送中，仍停留在首页并保持锁定。
    expect(screen.getByRole("button", { name: "创建中…" })).toBeDisabled();
    expect(input).toBeDisabled();
    expect(
      screen.queryByRole("heading", { name: "游戏列表" }),
    ).not.toBeInTheDocument();

    releaseSend();
    expect(
      await screen.findByRole("heading", { name: "游戏列表" }),
    ).toBeInTheDocument();
    const writes = backend.requests.filter(
      (request) =>
        request.method === "POST" &&
        (request.path === "/api/games" || request.path.endsWith("/messages")),
    );
    expect(writes.map((request) => request.path)).toEqual([
      "/api/games",
      "/api/games/new-game/messages",
    ]);
  });
});
