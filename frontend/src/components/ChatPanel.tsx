import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";

import type { Game, TimelineEvent } from "../api";

type Props = {
  game: Game | null;
  events: TimelineEvent[];
  running: boolean;
  streamReady: boolean;
  streamError: string | null;
  onSend: (content: string) => Promise<void>;
  onCancel: () => Promise<void>;
};

type TimelineItem =
  | { key: string; kind: "user"; content: string }
  | { key: string; kind: "reasoning"; runId: string; text: string }
  | { key: string; kind: "assistant"; runId: string; text: string }
  | {
      key: string;
      kind: "tool";
      name: string;
      args: unknown;
      finished?: TimelineEvent;
      /** 所在 run 已结束（失败/取消/重启中断）但缺少工具结果。 */
      interrupted?: boolean;
    }
  | { key: string; kind: "file"; path: string; summary: string }
  | {
      key: string;
      kind: "summary";
      compressedMessages: number;
      summaryLength: number;
    }
  | { key: string; kind: "final"; summary: string }
  | { key: string; kind: "failure"; message: string }
  | { key: string; kind: "cancelled" };

const TOOL_LABELS: Record<string, string> = {
  list_files: "查看文件列表",
  read_file: "读取文件",
  write_file: "写入文件",
  edit_file: "编辑文件",
  delete_file: "删除文件",
  finish: "结束本轮",
};

function buildTimeline(events: TimelineEvent[]): TimelineItem[] {
  const finishedByCall = new Map<string, TimelineEvent>();
  const terminalRuns = new Set<string>();
  for (const event of events) {
    if (event.type === "tool.finished" && event.callId) {
      finishedByCall.set(`${event.runId ?? ""}:${event.callId}`, event);
    }
    if (
      (event.type === "run.finished" ||
        event.type === "run.failed" ||
        event.type === "run.cancelled") &&
      event.runId
    ) {
      terminalRuns.add(event.runId);
    }
  }

  const items: TimelineItem[] = [];
  for (const event of events) {
    switch (event.type) {
      case "run.started":
        items.push({
          key: `user-${event.seq}`,
          kind: "user",
          content: event.content ?? "",
        });
        break;
      case "reasoning.delta": {
        const text = event.text ?? "";
        if (!text) break;
        const last = items[items.length - 1];
        if (last && last.kind === "reasoning" && last.runId === event.runId) {
          last.text += text;
        } else {
          items.push({
            key: `reasoning-${event.seq}`,
            kind: "reasoning",
            runId: event.runId ?? "",
            text,
          });
        }
        break;
      }
      case "assistant.delta": {
        const text = event.text ?? "";
        if (!text) break;
        const last = items[items.length - 1];
        if (last && last.kind === "assistant" && last.runId === event.runId) {
          last.text += text;
        } else {
          items.push({
            key: `assistant-${event.seq}`,
            kind: "assistant",
            runId: event.runId ?? "",
            text,
          });
        }
        break;
      }
      case "tool.started": {
        if (!event.callId) break;
        const finished = finishedByCall.get(`${event.runId ?? ""}:${event.callId}`);
        items.push({
          key: `tool-${event.seq}`,
          kind: "tool",
          name: event.name ?? "工具",
          args: event.args,
          finished,
          // 重启/异常中断时工具结果可能没来得及落盘；run 已终态就不应再显示“执行中”。
          interrupted:
            !finished && Boolean(event.runId && terminalRuns.has(event.runId)),
        });
        break;
      }
      case "file.changed":
        if (!event.path) break;
        items.push({
          key: `file-${event.seq}`,
          kind: "file",
          path: event.path,
          summary: event.summary ?? `已更新 ${event.path}`,
        });
        break;
      case "context.summarized":
        items.push({
          key: `summary-${event.seq}`,
          kind: "summary",
          compressedMessages: event.compressedMessages ?? 0,
          summaryLength: event.summaryLength ?? 0,
        });
        break;
      case "run.finished":
        items.push({
          key: `final-${event.seq}`,
          kind: "final",
          summary: event.summary ?? "本轮已完成。",
        });
        break;
      case "run.failed":
        items.push({
          key: `failure-${event.seq}`,
          kind: "failure",
          message: event.error ?? "运行失败。",
        });
        break;
      case "run.cancelled":
        items.push({
          key: `cancelled-${event.seq}`,
          kind: "cancelled",
        });
        break;
      default:
        break;
    }
  }
  return items;
}

function formatArgs(args: unknown): string {
  if (args === undefined) return "{}";
  try {
    return JSON.stringify(args, null, 2);
  } catch {
    return String(args);
  }
}

function ToolCard({ item }: { item: Extract<TimelineItem, { kind: "tool" }> }) {
  const finished = item.finished;
  const failed = finished?.ok === false;
  const status = finished
    ? failed
      ? "失败"
      : "完成"
    : item.interrupted
      ? "已中断"
      : "执行中…";
  const duration =
    finished && typeof finished.durationMs === "number"
      ? ` · ${finished.durationMs} ms`
      : "";
  const label = TOOL_LABELS[item.name] ?? item.name;

  return (
    <details className={`tool-card${failed ? " is-error" : ""}`}>
      <summary className="tool-summary">
        <span className="tool-name">{label}</span>
        <span className="tool-raw">{item.name}</span>
        <span className="tool-meta">
          {status}
          {duration}
        </span>
      </summary>
      <div className="tool-body">
        <div className="tool-section">
          <span className="tool-section-label">参数</span>
          <pre className="tool-pre">{formatArgs(item.args)}</pre>
        </div>
        {finished ? (
          <div className="tool-section">
            <span className="tool-section-label">{failed ? "错误" : "结果"}</span>
            <pre className="tool-pre">
              {failed ? finished.error ?? "" : finished.result ?? ""}
            </pre>
          </div>
        ) : null}
      </div>
    </details>
  );
}

export function ChatPanel({
  game,
  events,
  running,
  streamReady,
  streamError,
  onSend,
  onCancel,
}: Props) {
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const timelineRef = useRef<HTMLDivElement>(null);
  const items = useMemo(() => buildTimeline(events), [events]);

  useEffect(() => {
    setDraft("");
    setSendError(null);
    setCancelling(false);
  }, [game?.id]);

  useEffect(() => {
    if (!running) setCancelling(false);
  }, [running]);

  useEffect(() => {
    const node = timelineRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [events.length, items.length, running]);

  const canSend =
    Boolean(game) && !running && !sending && streamReady && !streamError;

  async function submit() {
    if (!canSend) return;
    const content = draft.trim();
    if (!content) {
      setSendError("请输入想做的游戏或修改内容。");
      return;
    }
    setSending(true);
    setSendError(null);
    try {
      await onSend(content);
      setDraft("");
    } catch (error) {
      setSendError(
        error instanceof Error && error.message
          ? error.message
          : "发送失败，请稍后重试。",
      );
    } finally {
      setSending(false);
    }
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== "Enter" || event.shiftKey) return;
    if (event.nativeEvent.isComposing) return;
    event.preventDefault();
    void submit();
  }

  async function stop() {
    if (cancelling) return;
    setCancelling(true);
    setSendError(null);
    try {
      await onCancel();
    } catch (error) {
      setCancelling(false);
      setSendError(
        error instanceof Error && error.message
          ? error.message
          : "停止失败，请稍后重试。",
      );
    }
  }

  let hint = "Enter 发送，Shift + Enter 换行";
  if (!game) {
    hint = "请先在左侧新建或选择一个游戏";
  } else if (running) {
    hint = cancelling
      ? "正在停止，当前工具步骤完成后会停下"
      : "正在生成中，可以点击停止；结束后可以继续发送";
  } else if (streamError) {
    hint = streamError;
  } else if (!streamReady) {
    hint = "正在连接事件流…";
  }

  return (
    <div className="panel-body chat-layout">
      <header className="panel-heading">
        <h2>对话</h2>
        {running ? (
          <>
            <span className="running-indicator" role="status">
              生成中…
            </span>
            <button
              type="button"
              className="stop-button"
              disabled={cancelling}
              onClick={() => void stop()}
            >
              {cancelling ? "正在停止…" : "停止"}
            </button>
          </>
        ) : null}
      </header>

      <div className="timeline-scroll" ref={timelineRef}>
        {!game ? (
          <div className="empty-state chat-empty">
            <p className="empty-title">还没有可对话的游戏</p>
            <p className="empty-hint">
              选择一个游戏后，在这里用中文描述你的想法，Agent 会帮你完成制作。
            </p>
          </div>
        ) : items.length === 0 ? (
          <div className="empty-state chat-empty">
            <p className="empty-title">还没有对话</p>
            <p className="empty-hint">
              用中文描述你想做的小游戏，Agent 会写文件、展示过程，写完后可以直接在右侧试玩。
            </p>
          </div>
        ) : (
          <ol className="timeline" aria-label="工作过程时间线">
            {items.map((item) => {
              switch (item.kind) {
                case "user":
                  return (
                    <li
                      key={item.key}
                      className="timeline-item timeline-item-user"
                    >
                      <div className="user-bubble">
                        <span className="bubble-role">你</span>
                        <p className="message-text">{item.content}</p>
                      </div>
                    </li>
                  );
                case "reasoning":
                  return (
                    <li key={item.key} className="timeline-item">
                      <details className="reasoning-card">
                        <summary className="reasoning-summary">思考</summary>
                        <p className="reasoning-text">{item.text}</p>
                      </details>
                    </li>
                  );
                case "assistant":
                  return (
                    <li key={item.key} className="timeline-item">
                      <div className="assistant-note">
                        <span className="bubble-role">Agent</span>
                        <p className="message-text">{item.text}</p>
                      </div>
                    </li>
                  );
                case "tool":
                  return (
                    <li key={item.key} className="timeline-item">
                      <ToolCard item={item} />
                    </li>
                  );
                case "file":
                  return (
                    <li key={item.key} className="timeline-item">
                      <div className="file-card">
                        <div className="file-card-head">
                          <span className="file-badge">文件变更</span>
                          <code className="file-path">{item.path}</code>
                        </div>
                        <p className="file-summary">{item.summary}</p>
                      </div>
                    </li>
                  );
                case "summary":
                  return (
                    <li key={item.key} className="timeline-item">
                      <div className="summary-card">
                        <span className="summary-badge">上下文摘要</span>
                        <p className="summary-text">
                          旧消息较长，已把 {item.compressedMessages} 条消息压缩成摘要（{item.summaryLength} 字），后续对话会继续参考这些要点。
                        </p>
                      </div>
                    </li>
                  );
                case "final":
                  return (
                    <li key={item.key} className="timeline-item">
                      <div className="final-card">
                        <span className="final-badge">本轮完成</span>
                        <p className="final-text">{item.summary}</p>
                      </div>
                    </li>
                  );
                case "failure":
                  return (
                    <li key={item.key} className="timeline-item">
                      <div className="error-card">
                        <span className="error-badge">生成失败</span>
                        <p className="error-text">{item.message}</p>
                      </div>
                    </li>
                  );
                case "cancelled":
                  return (
                    <li key={item.key} className="timeline-item">
                      <div className="cancelled-card">
                        <span className="cancelled-badge">已停止</span>
                        <p className="cancelled-text">
                          本轮已停止，已完成的步骤和文件都已保留，可以继续发送消息或直接试玩。
                        </p>
                      </div>
                    </li>
                  );
              }
            })}
          </ol>
        )}
      </div>

      <div className="composer" aria-label="消息输入区">
        <textarea
          className="composer-input"
          rows={3}
          placeholder={
            game ? "描述你想做的小游戏…" : "请先在左侧新建或选择一个游戏"
          }
          aria-label="消息输入"
          value={draft}
          disabled={!game}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={handleKeyDown}
        />
        {sendError ? (
          <p className="composer-error" role="alert">
            {sendError}
          </p>
        ) : null}
        <div className="composer-footer">
          <span className="composer-hint">{hint}</span>
          <button
            type="button"
            className="primary-button"
            disabled={!canSend || draft.trim().length === 0}
            onClick={() => void submit()}
          >
            {sending ? "发送中…" : "发送"}
          </button>
        </div>
      </div>
    </div>
  );
}
