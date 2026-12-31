import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { openHome } from "../test/appHarness";
import { makeGame } from "../test/fakeBackend";

async function openWorkbench(options?: Parameters<typeof openHome>[0]) {
  const app = await openHome(options);
  await app.user.click(screen.getByRole("button", { name: "我的" }));
  await app.user.click(screen.getByRole("menuitem", { name: "工作台" }));
  const gamesPanel = await screen.findByRole("complementary", {
    name: "游戏列表",
  });
  return { ...app, gamesPanel };
}

describe("工作台删除确认", () => {
  it("删除前显示应用内确认对话框，取消或按 Escape 关闭且不发送 DELETE", async () => {
    const { user, backend, gamesPanel } = await openWorkbench({
      games: [makeGame("game-1", "旧游戏")],
    });

    const deleteButton = await within(gamesPanel).findByRole("button", {
      name: "删除 旧游戏",
    });
    await user.click(deleteButton);

    const dialog = await screen.findByRole("dialog", { name: "删除游戏" });
    expect(
      within(dialog).getByText(
        "确定删除「旧游戏」吗？游戏文件会一并删除，无法恢复。",
      ),
    ).toBeInTheDocument();
    const cancelButton = within(dialog).getByRole("button", { name: "取消" });
    expect(
      within(dialog).getByRole("button", { name: "删除" }),
    ).toBeInTheDocument();
    // 打开后焦点进入对话框，默认落在破坏性较小的“取消”上。
    expect(cancelButton).toHaveFocus();

    await user.click(cancelButton);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(deleteButton).toHaveFocus();
    expect(
      beginDeletes(backend.requests),
    ).toEqual([]);
    expect(
      within(gamesPanel).getByRole("button", { name: /^旧游戏/ }),
    ).toBeInTheDocument();

    // Escape 关闭对话框并把焦点还给触发删除的按钮。
    await user.click(deleteButton);
    const reopened = await screen.findByRole("dialog", { name: "删除游戏" });
    expect(
      within(reopened).getByRole("button", { name: "取消" }),
    ).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(deleteButton).toHaveFocus();
    expect(beginDeletes(backend.requests)).toEqual([]);
  });

  it("确认删除后发送 DELETE，并从游戏列表移除该游戏", async () => {
    const { user, backend, gamesPanel } = await openWorkbench({
      games: [
        makeGame("game-1", "旧游戏"),
        makeGame("game-2", "第二个游戏"),
      ],
    });

    await user.click(
      await within(gamesPanel).findByRole("button", {
        name: "删除 旧游戏",
      }),
    );
    const dialog = await screen.findByRole("dialog", { name: "删除游戏" });
    await user.click(within(dialog).getByRole("button", { name: "删除" }));

    await waitFor(() => {
      expect(beginDeletes(backend.requests)).toEqual([
        { method: "DELETE", path: "/api/games/game-1" },
      ]);
    });
    expect(backend.state.games.map((game) => game.id)).toEqual(["game-2"]);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(() => {
      expect(
        within(gamesPanel).queryByRole("button", { name: /^旧游戏/ }),
      ).not.toBeInTheDocument();
    });
    expect(
      within(gamesPanel).getByRole("button", { name: /^第二个游戏/ }),
    ).toBeInTheDocument();
  });
});

function beginDeletes(requests: Array<{ method: string; path: string }>) {
  return requests
    .filter((request) => request.method === "DELETE")
    .map((request) => ({ method: request.method, path: request.path }));
}
