import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { TimelineEvent } from "../api";
import {
  gameWith,
  openWorkbench,
  streamFor,
  timeline,
} from "../test/appHarness";

function currentWaitSeconds(): number {
  const text = within(timeline()).getByText(/已等待 \d+ 秒/).textContent ?? "";
  const match = /已等待 (\d+) 秒/.exec(text);
  return match ? Number(match[1]) : Number.NaN;
}

describe("首字前等待占位", () => {
  it("run.started 后显示占位并按秒更新，首条旁白到达后被替换", async () => {
    const startedAt = Date.now() - 3000;
    const { backend } = await openWorkbench(
      gameWith(
        [
          {
            seq: 1,
            type: "run.started",
            runId: "run-1",
            content: "做游戏",
            startedAt,
          },
        ],
        true,
      ),
    );
    const list = await screen.findByRole("list", { name: "工作过程时间线" });
    expect(within(list).getByText("准备中")).toBeInTheDocument();
    // 占位显示在时间线末尾，并且刷新后按 run.started 的开始时间回算等待秒数。
    expect(list.lastElementChild?.textContent).toContain("准备中");
    const initialSeconds = currentWaitSeconds();
    expect(Number.isFinite(initialSeconds)).toBe(true);
    expect(initialSeconds).toBeGreaterThanOrEqual(3);

    await waitFor(
      () => {
        expect(
          within(list).getByText(new RegExp(`已等待 ${initialSeconds + 1} 秒`)),
        ).toBeInTheDocument();
      },
      { timeout: 2500 },
    );
    // 占位只在界面上计时，不触发任何写入事件的请求。
    expect(backend.requests.some((request) => request.method === "POST")).toBe(
      false,
    );

    const stream = streamFor("game-1");
    stream.push({
      seq: 2,
      type: "assistant.delta",
      runId: "run-1",
      text: "开始制作",
    });
    await screen.findByText("开始制作");
    await waitFor(() => {
      expect(within(list).queryByText("准备中")).not.toBeInTheDocument();
      expect(within(list).queryByText(/已等待/)).not.toBeInTheDocument();
    });
  });

  it("运行中的 run.started 经 SSE 到达后立即显示占位，终态事件后消失", async () => {
    await openWorkbench(gameWith([], true));
    const stream = await waitFor(() => streamFor("game-1"));
    stream.push({
      seq: 1,
      type: "run.started",
      runId: "run-1",
      content: "新一轮",
      startedAt: Date.now(),
    });
    const list = await screen.findByRole("list", { name: "工作过程时间线" });
    expect(within(list).getByText("新一轮")).toBeInTheDocument();
    expect(within(list).getByText("准备中")).toBeInTheDocument();

    stream.push({
      seq: 2,
      type: "run.finished",
      runId: "run-1",
      summary: "本轮完成。",
    });
    await screen.findByText("本轮完成。");
    await waitFor(() => {
      expect(within(list).queryByText("准备中")).not.toBeInTheDocument();
    });
  });

  it.each<[string, TimelineEvent, string | null]>([
    [
      "工具调用开始",
      {
        seq: 2,
        type: "tool.started",
        runId: "run-1",
        callId: "call-1",
        name: "write_file",
        args: { path: "index.html" },
      },
      "写入文件",
    ],
    [
      "工具进度（未来的 tool.progress）",
      { seq: 2, type: "tool.progress", runId: "run-1" },
      null,
    ],
  ])("收到%s后占位被真实内容替换", async (_label, event, expectedText) => {
    await openWorkbench(
      gameWith(
        [
          {
            seq: 1,
            type: "run.started",
            runId: "run-1",
            content: "做游戏",
            startedAt: Date.now() - 1000,
          },
        ],
        true,
      ),
    );
    const list = await screen.findByRole("list", { name: "工作过程时间线" });
    expect(within(list).getByText("准备中")).toBeInTheDocument();

    streamFor("game-1").push(event);
    await waitFor(() => {
      expect(within(list).queryByText("准备中")).not.toBeInTheDocument();
    });
    if (expectedText) {
      expect(await within(list).findByText(expectedText)).toBeInTheDocument();
    }
  });

  it("思考增量显示思考卡但不替换首字前占位，旁白到达后才替换", async () => {
    await openWorkbench(
      gameWith(
        [
          {
            seq: 1,
            type: "run.started",
            runId: "run-1",
            content: "做游戏",
            startedAt: Date.now() - 1000,
          },
        ],
        true,
      ),
    );
    const list = await screen.findByRole("list", { name: "工作过程时间线" });
    expect(within(list).getByText("准备中")).toBeInTheDocument();

    const stream = streamFor("game-1");
    stream.push({
      seq: 2,
      type: "reasoning.delta",
      runId: "run-1",
      text: "先想清楚",
    });
    // 思考内容照常显示，但按 spec 它不替换首字前占位。
    expect(await within(list).findByText("先想清楚")).toBeInTheDocument();
    expect(within(list).getByText("准备中")).toBeInTheDocument();

    stream.push({
      seq: 3,
      type: "assistant.delta",
      runId: "run-1",
      text: "开始制作",
    });
    await waitFor(() => {
      expect(within(list).queryByText("准备中")).not.toBeInTheDocument();
    });
    expect(await within(list).findByText("开始制作")).toBeInTheDocument();
  });

  it.each<[string, TimelineEvent, string]>([
    [
      "完成",
      { seq: 2, type: "run.finished", runId: "run-1", summary: "本轮完成。" },
      "本轮完成。",
    ],
    [
      "失败",
      { seq: 2, type: "run.failed", runId: "run-1", error: "运行失败。" },
      "运行失败。",
    ],
    ["停止", { seq: 2, type: "run.cancelled", runId: "run-1" }, "已停止"],
  ])("已%s的历史 run 刷新后不显示占位", async (_label, terminal, expected) => {
    await openWorkbench(
      gameWith(
        [
          {
            seq: 1,
            type: "run.started",
            runId: "run-1",
            content: "历史",
            startedAt: Date.now() - 5000,
          },
          terminal,
        ],
        false,
      ),
    );
    const list = await screen.findByRole("list", { name: "工作过程时间线" });
    expect(await within(list).findByText(expected)).toBeInTheDocument();
    expect(within(list).queryByText("准备中")).not.toBeInTheDocument();
    expect(within(list).queryByText(/已等待/)).not.toBeInTheDocument();
  });

  it("刷新后 run 仍在运行但已有内容事件时不显示占位", async () => {
    await openWorkbench(
      gameWith(
        [
          {
            seq: 1,
            type: "run.started",
            runId: "run-1",
            content: "做游戏",
            startedAt: Date.now() - 5000,
          },
          {
            seq: 2,
            type: "assistant.delta",
            runId: "run-1",
            text: "已经开始了",
          },
        ],
        true,
      ),
    );
    const list = await screen.findByRole("list", { name: "工作过程时间线" });
    expect(await within(list).findByText("已经开始了")).toBeInTheDocument();
    expect(within(list).queryByText("准备中")).not.toBeInTheDocument();
  });

  it("旧事件缺少 startedAt 时占位降级显示且不展示等待秒数", async () => {
    await openWorkbench(
      gameWith(
        [{ seq: 1, type: "run.started", runId: "run-1", content: "旧游戏" }],
        true,
      ),
    );
    const list = await screen.findByRole("list", { name: "工作过程时间线" });
    expect(within(list).getByText("准备中")).toBeInTheDocument();
    expect(within(list).queryByText(/已等待/)).not.toBeInTheDocument();

    streamFor("game-1").push({
      seq: 2,
      type: "tool.started",
      runId: "run-1",
      callId: "call-1",
      name: "read_file",
      args: { path: "index.html" },
    });
    await waitFor(() => {
      expect(within(list).queryByText("准备中")).not.toBeInTheDocument();
    });
    expect(await within(list).findByText("读取文件")).toBeInTheDocument();
  });

  it("占位把 live region 放在静态“准备中”徽标上，不随秒数文本播报", async () => {
    await openWorkbench(
      gameWith(
        [
          {
            seq: 1,
            type: "run.started",
            runId: "run-1",
            content: "做游戏",
            startedAt: Date.now() - 1000,
          },
        ],
        true,
      ),
    );
    const list = await screen.findByRole("list", { name: "工作过程时间线" });
    const badge = within(list).getByText("准备中");
    expect(badge).toHaveAttribute("role", "status");
    expect(badge).toHaveAttribute("aria-live", "polite");
    const card = badge.closest(".waiting-card");
    expect(card).not.toBeNull();
    expect(card).not.toHaveAttribute("role");
    // 每秒变化的等待秒数文本不在 live region 内。
    expect(
      within(card as HTMLElement)
        .getByText(/已等待 \d+ 秒/)
        .closest("[role='status']"),
    ).toBeNull();
  });
});
