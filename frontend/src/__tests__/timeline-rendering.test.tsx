import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { TimelineEvent } from "../api";
import { openHome } from "../test/appHarness";
import { makeGame } from "../test/fakeBackend";
import { FakeEventSource } from "../test/fakeEventSource";

type HomeOptions = Parameters<typeof openHome>[0];

async function openWorkbench(options: HomeOptions = {}) {
  const app = await openHome(options);
  await app.user.click(screen.getByRole("button", { name: "我的" }));
  await app.user.click(screen.getByRole("menuitem", { name: "工作台" }));
  await screen.findByRole("heading", { name: "游戏列表" });
  return app;
}

function timeline() {
  return screen.getByRole("list", { name: "工作过程时间线" });
}

function streamFor(gameId: string): FakeEventSource {
  const stream = FakeEventSource.instances.find((candidate) =>
    candidate.url.includes(
      `/api/games/${encodeURIComponent(gameId)}/stream`,
    ),
  );
  if (!stream) throw new Error(`没有找到 ${gameId} 的事件流`);
  return stream;
}

function gameWith(events: TimelineEvent[], options: HomeOptions = {}) {
  return {
    games: [makeGame("game-1", "旧游戏")],
    events: { "game-1": events },
    ...options,
  };
}

function argsPre(card: HTMLElement): HTMLPreElement | null {
  return (
    Array.from(card.querySelectorAll<HTMLPreElement>(".tool-pre")).find(
      (pre) => pre.textContent?.includes('"path": "index.html"'),
    ) ?? null
  );
}

describe("时间线渲染", () => {
  it("流式事件追加到当前时间线：旁白合并、工具卡更新且不重复", async () => {
    const { container } = await openWorkbench(
      gameWith([
        { seq: 1, type: "run.started", runId: "run-1", content: "第一轮" },
        {
          seq: 2,
          type: "run.finished",
          runId: "run-1",
          summary: "第一轮完成。",
        },
      ]),
    );
    await screen.findByText("第一轮完成。");
    const stream = streamFor("game-1");

    stream.push({
      seq: 3,
      type: "run.started",
      runId: "run-2",
      content: "第二轮",
    });
    stream.push({
      seq: 4,
      type: "assistant.delta",
      runId: "run-2",
      text: "正在",
    });
    stream.push({
      seq: 5,
      type: "assistant.delta",
      runId: "run-2",
      text: "准备",
    });
    stream.push({
      seq: 6,
      type: "tool.started",
      runId: "run-2",
      callId: "call-1",
      name: "write_file",
      args: { path: "index.html" },
    });
    stream.push({
      seq: 7,
      type: "tool.finished",
      runId: "run-2",
      callId: "call-1",
      name: "write_file",
      ok: true,
      durationMs: 12,
      result: "ok",
    });

    await waitFor(() => {
      expect(screen.getByText("第二轮")).toBeInTheDocument();
      expect(screen.getByText("正在准备")).toBeInTheDocument();
      expect(screen.getByText("写入文件")).toBeInTheDocument();
      expect(screen.getByText(/完成 · 12 ms/)).toBeInTheDocument();
    });
    expect(within(timeline()).getAllByText("写入文件")).toHaveLength(1);
    expect(container.querySelectorAll(".tool-card")).toHaveLength(1);
  });

  it("工具卡折叠时不渲染参数内容，展开后显示与历史一致的完整参数", async () => {
    const { user } = await openWorkbench(
      gameWith([
        { seq: 1, type: "run.started", runId: "run-1", content: "写个页面" },
        {
          seq: 2,
          type: "tool.started",
          runId: "run-1",
          callId: "call-1",
          name: "write_file",
          args: { path: "index.html", content: "<h1>你好</h1>" },
        },
        {
          seq: 3,
          type: "tool.finished",
          runId: "run-1",
          callId: "call-1",
          name: "write_file",
          ok: true,
          durationMs: 9,
          result: "已写入",
        },
        {
          seq: 4,
          type: "run.finished",
          runId: "run-1",
          summary: "第一轮完成。",
        },
      ]),
    );
    await screen.findByText("第一轮完成。");

    const card = timeline().querySelector<HTMLDetailsElement>(
      "details.tool-card",
    );
    expect(card).not.toBeNull();
    expect(card!.open).toBe(false);
    // 折叠状态下参数不进入页面，也就不需要格式化大段参数。
    expect(argsPre(card!)).toBeNull();

    await user.click(card!.querySelector("summary")!);

    await waitFor(() => {
      const args = argsPre(card!);
      expect(args?.textContent).toContain('"path": "index.html"');
      expect(args?.textContent).toContain('"content": "<h1>你好</h1>"');
    });
    expect(card!.open).toBe(true);

    await user.click(card!.querySelector("summary")!);
    await waitFor(() => {
      expect(argsPre(card!)).toBeNull();
    });
  });

  it("已展开的工具卡在后续流式事件到来后保持展开，内容不被重建", async () => {
    const { user } = await openWorkbench(
      gameWith([
        { seq: 1, type: "run.started", runId: "run-1", content: "第一轮" },
        {
          seq: 2,
          type: "tool.started",
          runId: "run-1",
          callId: "call-1",
          name: "write_file",
          args: { path: "index.html", content: "旧文件内容" },
        },
        {
          seq: 3,
          type: "tool.finished",
          runId: "run-1",
          callId: "call-1",
          name: "write_file",
          ok: true,
          durationMs: 9,
          result: "已写入",
        },
        {
          seq: 4,
          type: "run.finished",
          runId: "run-1",
          summary: "第一轮完成。",
        },
      ]),
    );
    await screen.findByText("第一轮完成。");
    const card = timeline().querySelector<HTMLDetailsElement>(
      "details.tool-card",
    );
    expect(card).not.toBeNull();
    await user.click(card!.querySelector("summary")!);
    await waitFor(() => {
      expect(argsPre(card!)).not.toBeNull();
    });

    const stream = streamFor("game-1");
    stream.push({
      seq: 5,
      type: "run.started",
      runId: "run-2",
      content: "第二轮",
    });
    stream.push({
      seq: 6,
      type: "assistant.delta",
      runId: "run-2",
      text: "继续修改",
    });
    stream.push({
      seq: 7,
      type: "tool.started",
      runId: "run-2",
      callId: "call-2",
      name: "read_file",
      args: { path: "index.html" },
    });

    await waitFor(() => {
      expect(screen.getByText("继续修改")).toBeInTheDocument();
      expect(screen.getByText("读取文件")).toBeInTheDocument();
    });
    expect(card!.isConnected).toBe(true);
    expect(card!.open).toBe(true);
    expect(argsPre(card!)?.textContent).toContain("旧文件内容");
  });

  it("刷新后回放完整历史：长时间线的每张卡都在，旧事件和终态卡按原样渲染", async () => {
    const events: TimelineEvent[] = [];
    let seq = 0;
    const add = (event: Omit<TimelineEvent, "seq">) => {
      seq += 1;
      events.push({ seq, ...event });
    };
    add({ type: "run.started", runId: "run-1", content: "做一个长游戏" });
    add({ type: "reasoning.delta", runId: "run-1", text: "先规划" });
    add({ type: "assistant.delta", runId: "run-1", text: "开始写入" });
    for (let index = 0; index < 20; index += 1) {
      add({
        type: "tool.started",
        runId: "run-1",
        callId: `call-${index}`,
        name: "write_file",
        args: { path: `file-${index}.js` },
      });
      add({
        type: "tool.finished",
        runId: "run-1",
        callId: `call-${index}`,
        name: "write_file",
        ok: true,
        durationMs: index,
        result: "ok",
      });
      add({
        type: "file.changed",
        runId: "run-1",
        path: `file-${index}.js`,
        summary: `已更新 file-${index}.js`,
      });
    }
    add({
      type: "context.summarized",
      runId: "run-1",
      compressedMessages: 2,
      summaryLength: 50,
    });
    add({
      type: "run.finished",
      runId: "run-1",
      summary: "长游戏完成。",
    });
    add({ type: "run.started", runId: "run-2", content: "第二轮" });
    add({
      type: "tool.started",
      runId: "run-2",
      callId: "call-2-1",
      name: "read_file",
      args: { path: "index.html" },
    });
    add({ type: "run.failed", runId: "run-2", error: "模型返回错误" });
    add({ type: "run.started", runId: "run-3", content: "第三轮" });
    add({ type: "run.cancelled", runId: "run-3" });

    await openWorkbench(gameWith(events));

    const list = await screen.findByRole("list", {
      name: "工作过程时间线",
    });
    expect(within(list).getAllByText("写入文件")).toHaveLength(20);
    expect(within(list).getAllByText("文件变更")).toHaveLength(20);
    expect(within(list).getByText("先规划")).toBeInTheDocument();
    expect(within(list).getByText("开始写入")).toBeInTheDocument();
    expect(
      within(list).getByText(/已把 2 条消息压缩成摘要（50 字）/),
    ).toBeInTheDocument();
    expect(within(list).getByText("长游戏完成。")).toBeInTheDocument();
    expect(within(list).getByText("模型返回错误")).toBeInTheDocument();
    expect(within(list).getByText("已停止")).toBeInTheDocument();
    // 失败前尚未完成的工具卡显示已中断，不假装仍在执行。
    expect(within(list).getByText("已中断")).toBeInTheDocument();
  });

  it("切换游戏后时间线显示所选游戏的完整历史", async () => {
    const app = await openWorkbench({
      games: [makeGame("game-a", "游戏 A"), makeGame("game-b", "游戏 B")],
      events: {
        "game-a": [
          { seq: 1, type: "run.started", runId: "run-a", content: "A 的历史" },
        ],
        "game-b": [
          { seq: 1, type: "run.started", runId: "run-b", content: "B 的历史" },
        ],
      },
    });
    await screen.findByText("A 的历史");

    const gamesPanel = screen.getByRole("complementary", {
      name: "游戏列表",
    });
    await app.user.click(
      within(gamesPanel).getByRole("button", { name: /^游戏 B/ }),
    );

    await screen.findByText("B 的历史");
    expect(screen.queryByText("A 的历史")).not.toBeInTheDocument();
  });

  it("流式追加新内容后自动滚动到底部", async () => {
    const { container } = await openWorkbench(
      gameWith([
        { seq: 1, type: "run.started", runId: "run-1", content: "第一轮" },
        {
          seq: 2,
          type: "run.finished",
          runId: "run-1",
          summary: "第一轮完成。",
        },
      ]),
    );
    await screen.findByText("第一轮完成。");
    const scroll = container.querySelector<HTMLDivElement>(".timeline-scroll");
    expect(scroll).not.toBeNull();
    Object.defineProperty(scroll!, "scrollHeight", {
      configurable: true,
      get: () => 640,
    });
    scroll!.scrollTop = 0;

    const stream = streamFor("game-1");
    stream.push({
      seq: 3,
      type: "run.started",
      runId: "run-2",
      content: "第二轮",
    });

    await screen.findByText("第二轮");
    await waitFor(() => {
      expect(scroll!.scrollTop).toBe(640);
    });
  });

  it("重连补发的重复 seq 事件不会重复渲染", async () => {
    await openWorkbench(
      gameWith([
        { seq: 1, type: "run.started", runId: "run-1", content: "第一轮" },
      ]),
    );
    const stream = streamFor("game-1");
    stream.push({
      seq: 2,
      type: "assistant.delta",
      runId: "run-1",
      text: "新旁白",
    });
    await screen.findByText("新旁白");

    stream.push({
      seq: 2,
      type: "assistant.delta",
      runId: "run-1",
      text: "重复旁白",
    });
    stream.push({
      seq: 1,
      type: "run.started",
      runId: "run-1",
      content: "旧消息",
    });
    stream.push({
      seq: 3,
      type: "run.finished",
      runId: "run-1",
      summary: "结束。",
    });

    await screen.findByText("结束。");
    expect(screen.queryByText("重复旁白")).not.toBeInTheDocument();
    expect(screen.getAllByText("第一轮")).toHaveLength(1);
  });
});
