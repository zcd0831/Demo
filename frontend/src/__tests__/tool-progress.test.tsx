import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  gameWith,
  openWorkbench,
  streamFor,
  timeline,
} from "../test/appHarness";

function pendingCards(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(".tool-card.is-pending"));
}

function toolCards(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(".tool-card"));
}

function pendingElapsedSeconds(card: HTMLElement): number {
  const text = within(card).getByText(/已耗时 \d+ 秒/).textContent ?? "";
  const match = /已耗时 (\d+) 秒/.exec(text);
  return match ? Number(match[1]) : Number.NaN;
}

describe("工具调用进度", () => {
  it("参数生成期间显示 pending 卡：工具名、可解析路径、参数大小与已耗时，不显示参数原文", async () => {
    const { container } = await openWorkbench(
      gameWith([
        { seq: 1, type: "run.started", runId: "run-1", content: "写一个游戏" },
        {
          seq: 2,
          type: "tool.progress",
          runId: "run-1",
          callId: "call-1",
          name: "write_file",
          argsChars: 1234,
          path: "index.html",
          elapsedMs: 2000,
          // 即使事件意外带着参数原文，pending 卡也不应该展示。
          args: { path: "index.html", content: "绝不能显示的参数原文" },
        },
      ]),
    );
    await screen.findByText("正在生成参数…");

    const card = pendingCards(container)[0];
    expect(card).toBeDefined();
    expect(within(card).getByText("写入文件")).toBeInTheDocument();
    expect(within(card).getByText("write_file")).toBeInTheDocument();
    expect(within(card).getByText("index.html")).toBeInTheDocument();
    expect(within(card).getByText(/已生成 1234 字符/)).toBeInTheDocument();
    expect(within(card).getByText(/已耗时 2 秒/)).toBeInTheDocument();
    expect(card.textContent).not.toContain("绝不能显示的参数原文");
    expect(card.querySelector("pre")).toBeNull();
  });

  it("pending 卡的已耗时每秒本地更新，模型暂停输出时仍持续", async () => {
    const { container } = await openWorkbench(
      gameWith([
        { seq: 1, type: "run.started", runId: "run-1", content: "写一个游戏" },
        {
          seq: 2,
          type: "tool.progress",
          runId: "run-1",
          callId: "call-1",
          name: "write_file",
          argsChars: 5,
          path: "index.html",
          elapsedMs: 0,
        },
      ]),
    );
    await screen.findByText("正在生成参数…");
    const card = pendingCards(container)[0];
    expect(within(card).getByText(/已耗时 0 秒/)).toBeInTheDocument();

    // 没有新的 SSE 事件时，耗时也自己往前走。
    await waitFor(
      () => {
        expect(within(card).getByText(/已耗时 1 秒/)).toBeInTheDocument();
      },
      { timeout: 3000 },
    );
  });

  it("刷新或重连后按 tool.progress.startedAt 还原已耗时，模型暂停时不跳回最后事件的 elapsedMs", async () => {
    const startedAt = Date.now() - 30_000;
    const { container } = await openWorkbench(
      gameWith(
        [
          {
            seq: 1,
            type: "run.started",
            runId: "run-1",
            content: "写一个游戏",
            startedAt,
          },
          {
            seq: 2,
            type: "tool.progress",
            runId: "run-1",
            callId: "call-1",
            name: "write_file",
            argsChars: 500,
            path: "index.html",
            elapsedMs: 500,
            startedAt,
          },
        ],
        true,
      ),
    );
    await screen.findByText("正在生成参数…");
    const card = pendingCards(container)[0];
    // 最后一条进度只走了 0.5 秒，但模型已经暂停约 30 秒；刷新后要按
    // 调用开始时间继续计时，而不是回到最后一条事件的 elapsedMs。
    expect(pendingElapsedSeconds(card)).toBeGreaterThanOrEqual(29);
  });

  it("同一调用的后续进度只更新同一张 pending 卡：大小与路径随参数生成补齐", async () => {
    const { container } = await openWorkbench(
      gameWith([
        { seq: 1, type: "run.started", runId: "run-1", content: "写一个游戏" },
      ]),
    );
    const stream = streamFor("game-1");
    stream.push({
      seq: 2,
      type: "tool.progress",
      runId: "run-1",
      callId: "call-1",
      name: "write_file",
      argsChars: 10,
      elapsedMs: 100,
    });
    await screen.findByText(/已生成 10 字符/);
    expect(pendingCards(container)).toHaveLength(1);
    expect(pendingCards(container)[0].querySelector(".tool-path")).toBeNull();

    stream.push({
      seq: 3,
      type: "tool.progress",
      runId: "run-1",
      callId: "call-1",
      name: "write_file",
      argsChars: 200,
      path: "index.html",
      elapsedMs: 700,
    });
    await waitFor(() => {
      const card = pendingCards(container)[0];
      expect(within(card).getByText(/已生成 200 字符/)).toBeInTheDocument();
      expect(within(card).getByText("index.html")).toBeInTheDocument();
    });
    expect(pendingCards(container)).toHaveLength(1);
    expect(toolCards(container)).toHaveLength(1);
  });

  it("tool.started 到达后同一张 pending 卡变成完整工具卡，不出现重复卡", async () => {
    const { container } = await openWorkbench(
      gameWith([
        { seq: 1, type: "run.started", runId: "run-1", content: "写一个游戏" },
      ]),
    );
    const stream = streamFor("game-1");
    stream.push({
      seq: 2,
      type: "tool.progress",
      runId: "run-1",
      callId: "call-1",
      name: "write_file",
      argsChars: 99,
      path: "index.html",
      elapsedMs: 500,
    });
    await screen.findByText("正在生成参数…");
    expect(pendingCards(container)).toHaveLength(1);
    expect(toolCards(container)).toHaveLength(1);

    stream.push({
      seq: 3,
      type: "tool.started",
      runId: "run-1",
      callId: "call-1",
      name: "write_file",
      args: { path: "index.html", content: "<!doctype html><html></html>" },
    });

    await waitFor(() => {
      expect(screen.getByText("执行中…")).toBeInTheDocument();
    });
    expect(screen.queryByText("正在生成参数…")).not.toBeInTheDocument();
    expect(toolCards(container)).toHaveLength(1);
    expect(pendingCards(container)).toHaveLength(0);
    expect(within(timeline()).getAllByText("写入文件")).toHaveLength(1);
  });

  it("名称补全前 pending 卡降级显示“工具”，同一 callId 补全后原地显示真实名称", async () => {
    const { container } = await openWorkbench(
      gameWith([
        { seq: 1, type: "run.started", runId: "run-1", content: "写一个游戏" },
      ]),
    );
    const stream = streamFor("game-1");
    stream.push({
      seq: 2,
      type: "tool.progress",
      runId: "run-1",
      callId: "call-1",
      name: "",
      argsChars: 10,
      elapsedMs: 100,
    });
    await screen.findByText(/已生成 10 字符/);
    const unnamedCard = pendingCards(container)[0];
    expect(unnamedCard).toBeDefined();
    expect(unnamedCard.textContent).toContain("工具");
    expect(toolCards(container)).toHaveLength(1);

    // 只补名称、参数大小不变：同一张卡原地更新，不新增卡片。
    stream.push({
      seq: 3,
      type: "tool.progress",
      runId: "run-1",
      callId: "call-1",
      name: "write_file",
      argsChars: 10,
      elapsedMs: 100,
    });
    await waitFor(() => {
      expect(
        within(pendingCards(container)[0]).getByText("写入文件"),
      ).toBeInTheDocument();
    });
    const namedCard = pendingCards(container)[0];
    expect(within(namedCard).getByText("write_file")).toBeInTheDocument();
    expect(within(namedCard).queryByText("工具")).not.toBeInTheDocument();
    expect(within(namedCard).getByText(/已生成 10 字符/)).toBeInTheDocument();
    expect(within(namedCard).getByText("正在生成参数…")).toBeInTheDocument();
    expect(pendingCards(container)).toHaveLength(1);
    expect(toolCards(container)).toHaveLength(1);

    stream.push({
      seq: 4,
      type: "tool.started",
      runId: "run-1",
      callId: "call-1",
      name: "write_file",
      args: { path: "index.html", content: "<!doctype html><html></html>" },
    });
    await waitFor(() => {
      expect(screen.getByText("执行中…")).toBeInTheDocument();
    });
    expect(pendingCards(container)).toHaveLength(0);
    expect(toolCards(container)).toHaveLength(1);
    expect(within(timeline()).getAllByText("写入文件")).toHaveLength(1);
  });

  it("旧进度事件缺少名称字段时 pending 卡仍降级显示“工具”", async () => {
    const { container } = await openWorkbench(
      gameWith([
        { seq: 1, type: "run.started", runId: "run-1", content: "旧游戏" },
        { seq: 2, type: "tool.progress", runId: "run-1", callId: "call-old" },
      ]),
    );
    await screen.findByText("正在生成参数…");
    const cards = pendingCards(container);
    expect(cards).toHaveLength(1);
    expect(cards[0].textContent).toContain("工具");
  });

  it("同一条模型消息里的多个并行调用各自显示 pending 卡", async () => {
    const { container } = await openWorkbench(
      gameWith([
        { seq: 1, type: "run.started", runId: "run-1", content: "同时改两个文件" },
        {
          seq: 2,
          type: "tool.progress",
          runId: "run-1",
          callId: "call-a",
          name: "read_file",
          argsChars: 21,
          path: "a.js",
          elapsedMs: 100,
        },
        {
          seq: 3,
          type: "tool.progress",
          runId: "run-1",
          callId: "call-b",
          name: "write_file",
          argsChars: 500,
          path: "b.js",
          elapsedMs: 200,
        },
      ]),
    );
    await waitFor(() => {
      expect(pendingCards(container)).toHaveLength(2);
    });
    const cards = pendingCards(container);
    expect(within(cards[0]).getByText("读取文件")).toBeInTheDocument();
    expect(within(cards[0]).getByText("a.js")).toBeInTheDocument();
    expect(within(cards[1]).getByText("写入文件")).toBeInTheDocument();
    expect(within(cards[1]).getByText("b.js")).toBeInTheDocument();
    expect(within(cards[1]).getByText(/已生成 500 字符/)).toBeInTheDocument();
  });

  it("并行调用的最终时间线顺序与 tool.started 顺序一致", async () => {
    const { container } = await openWorkbench(
      gameWith([
        { seq: 1, type: "run.started", runId: "run-1", content: "同时改两个文件" },
        {
          seq: 2,
          type: "tool.progress",
          runId: "run-1",
          callId: "call-a",
          name: "read_file",
          argsChars: 21,
          path: "a.js",
          elapsedMs: 100,
        },
        {
          seq: 3,
          type: "tool.progress",
          runId: "run-1",
          callId: "call-b",
          name: "write_file",
          argsChars: 500,
          path: "b.js",
          elapsedMs: 200,
        },
        {
          seq: 4,
          type: "tool.started",
          runId: "run-1",
          callId: "call-b",
          name: "write_file",
          args: { path: "b.js" },
        },
        {
          seq: 5,
          type: "tool.started",
          runId: "run-1",
          callId: "call-a",
          name: "read_file",
          args: { path: "a.js" },
        },
      ]),
    );
    await waitFor(() => {
      expect(toolCards(container)).toHaveLength(2);
      expect(pendingCards(container)).toHaveLength(0);
    });
    const cards = toolCards(container);
    expect(cards[0].textContent).toContain("写入文件");
    expect(cards[1].textContent).toContain("读取文件");
    expect(pendingCards(container)).toHaveLength(0);
  });

  it.each([
    ["run.cancelled", "已取消（参数未生成完）"],
    ["run.failed", "已中断（参数未生成完）"],
  ])(
    "参数生成期间 run 终态为 %s 时 pending 卡保留并标记为中断/取消",
    async (terminalType, expectedText) => {
      const { container } = await openWorkbench(
        gameWith([
          { seq: 1, type: "run.started", runId: "run-1", content: "写一个游戏" },
          {
            seq: 2,
            type: "tool.progress",
            runId: "run-1",
            callId: "call-1",
            name: "write_file",
            argsChars: 40,
            path: "index.html",
            elapsedMs: 300,
          },
          terminalType === "run.cancelled"
            ? { seq: 3, type: terminalType, runId: "run-1" }
            : { seq: 3, type: terminalType, runId: "run-1", error: "模型失败" },
        ]),
      );
      await screen.findByText(expectedText);
      const cards = pendingCards(container);
      expect(cards).toHaveLength(1);
      expect(within(cards[0]).getByText("写入文件")).toBeInTheDocument();
      expect(within(cards[0]).getByText(/已生成 40 字符/)).toBeInTheDocument();
    },
  );

  it("回放时已有 tool.started 的调用不显示中间进度卡，也不重复", async () => {
    const { container } = await openWorkbench(
      gameWith([
        { seq: 1, type: "run.started", runId: "run-1", content: "写一个游戏" },
        {
          seq: 2,
          type: "tool.progress",
          runId: "run-1",
          callId: "call-1",
          name: "write_file",
          argsChars: 100,
          path: "index.html",
          elapsedMs: 200,
        },
        {
          seq: 3,
          type: "tool.started",
          runId: "run-1",
          callId: "call-1",
          name: "write_file",
          args: { path: "index.html", content: "<!doctype html>" },
        },
        {
          seq: 4,
          type: "tool.progress",
          runId: "run-1",
          callId: "call-1",
          name: "write_file",
          argsChars: 200,
          path: "index.html",
          elapsedMs: 700,
        },
        {
          seq: 5,
          type: "tool.finished",
          runId: "run-1",
          callId: "call-1",
          name: "write_file",
          ok: true,
          durationMs: 9,
          result: "已写入",
        },
        {
          seq: 6,
          type: "run.finished",
          runId: "run-1",
          summary: "完成。",
        },
      ]),
    );
    await screen.findByText("完成。");
    expect(toolCards(container)).toHaveLength(1);
    expect(pendingCards(container)).toHaveLength(0);
    expect(within(timeline()).getByText(/完成 · 9 ms/)).toBeInTheDocument();
  });

  it("旧事件缺少新字段时降级显示，不抛错", async () => {
    const { container } = await openWorkbench(
      gameWith([
        { seq: 1, type: "run.started", runId: "run-1", content: "旧游戏" },
        { seq: 2, type: "tool.progress", runId: "run-1", callId: "call-old" },
        {
          seq: 3,
          type: "tool.started",
          runId: "run-1",
          callId: "call-old",
        },
        { seq: 4, type: "run.finished", runId: "run-1", summary: "旧记录完成。" },
      ]),
    );
    await screen.findByText("旧记录完成。");
    const card = toolCards(container)[0];
    expect(card).toBeDefined();
    expect(card.textContent).toContain("工具");
    // 缺少参数时仍渲染正式工具卡，并按 run 已终态显示为已中断。
    expect(card.tagName).toBe("DETAILS");
    expect(within(card).getByText("已中断")).toBeInTheDocument();
  });
});
