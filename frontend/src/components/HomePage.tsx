import { useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import { createGame, deleteGame, logout, sendMessage } from "../api";
import { messageOf } from "../errors";
import { BrandMark } from "./BrandMark";
import { HomeUserMenu } from "./HomeUserMenu";

type Props = {
  /** 游戏与首条消息都创建成功后，把要选中的游戏交给工作台。 */
  onGameCreated: (gameId: string) => void;
  /** 从“我的”菜单进入工作台。 */
  onOpenWorkbench: () => void;
  /** 退出接口完成后回到登录页。 */
  onLoggedOut: () => void;
};

/** 首页只向用户展示可读中文，网络层异常的英文技术信息用兜底文案代替。 */
function readableHomeError(error: unknown, fallback: string): string {
  const message = messageOf(error, fallback).trim();
  return /[\u4e00-\u9fff]/.test(message) ? message : fallback;
}

/** 清理请求失败时，在原始发送错误之后补充空游戏可能残留的说明。 */
function withCleanupNotice(message: string): string {
  const base = message.replace(/[。.!！？?\s]+$/u, "");
  return `${base}。刚才创建的空游戏可能仍然留在工作台列表中，请稍后到工作台手动删除。`;
}

const EXAMPLE_PROMPTS = [
  "做一个贪吃蛇小游戏",
  "做一个打砖块小游戏",
  "做一个接星星的小游戏",
  "做一个像素风跳跃小游戏",
];

export function HomePage({
  onGameCreated,
  onOpenWorkbench,
  onLoggedOut,
}: Props) {
  const [idea, setIdea] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const submittingRef = useRef(false);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const loggingOutRef = useRef(false);

  function applyExample(prompt: string) {
    setIdea(prompt);
    inputRef.current?.focus();
  }

  async function submitIdea() {
    if (submittingRef.current) return;
    const content = idea.trim();
    if (!content) return;

    submittingRef.current = true;
    setSubmitting(true);
    setError(null);
    try {
      // 首屏提交是一次连续动作：先建游戏，再把想法作为第一条消息发出去，
      // 只有两步都成功才进入工作台。
      const game = await createGame();
      try {
        await sendMessage(game.id, content);
      } catch (sendErr) {
        const sendError = readableHomeError(
          sendErr,
          "首条消息发送失败，请稍后重试。",
        );
        // 游戏已经建成但首条消息没发出去：清理这个空游戏，失败也留在首页。
        try {
          await deleteGame(game.id);
          setError(sendError);
        } catch {
          // 清理失败不能丢掉发送错误，并要告诉用户空游戏可能还在。
          setError(withCleanupNotice(sendError));
        }
        return;
      }
      onGameCreated(game.id);
    } catch (err) {
      setError(readableHomeError(err, "创建游戏失败，请稍后重试。"));
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void submitIdea();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== "Enter" || event.shiftKey) return;
    if (event.nativeEvent.isComposing) return;
    event.preventDefault();
    void submitIdea();
  }

  async function handleLogout() {
    if (loggingOutRef.current) return;
    loggingOutRef.current = true;
    try {
      await logout();
    } catch {
      // 即使退出请求失败也回到登录页；后续请求会再次要求登录。
    } finally {
      loggingOutRef.current = false;
      onLoggedOut();
    }
  }

  return (
    <div className="home-page">
      <header className="home-topbar">
        <div className="home-brand">
          <BrandMark className="home-brand-mark" />
          <span className="home-brand-name">小游戏工坊</span>
        </div>
        <HomeUserMenu
          onOpenWorkbench={onOpenWorkbench}
          onLogout={handleLogout}
        />
      </header>

      <main className="home-main">
        <section className="home-hero" aria-labelledby="home-title">
          <h1 id="home-title" className="home-title">
            用对话，做出可玩的小游戏
          </h1>
          <p className="home-subtitle">
            描述你的想法，Agent 写好代码后可以直接试玩
          </p>

          <form className="home-composer" onSubmit={handleSubmit} noValidate>
            <textarea
              ref={inputRef}
              className="home-input"
              rows={5}
              aria-label="描述你想做的网页小游戏"
              placeholder="描述你想做的网页小游戏……"
              value={idea}
              autoFocus
              disabled={submitting}
              onChange={(event) => setIdea(event.target.value)}
              onKeyDown={handleKeyDown}
            />
            {error ? (
              <p className="form-error home-error" role="alert">
                {error}
              </p>
            ) : null}
            <div className="home-composer-footer">
              <button
                type="submit"
                className="primary-button home-start-button"
                disabled={submitting || idea.trim().length === 0}
              >
                {submitting ? (
                  "创建中…"
                ) : (
                  <>
                    开始
                    <span aria-hidden="true"> →</span>
                  </>
                )}
              </button>
            </div>
          </form>

          <div className="home-examples" aria-label="示例提示词">
            {EXAMPLE_PROMPTS.map((prompt) => (
              <button
                key={prompt}
                type="button"
                className="home-example-button"
                disabled={submitting}
                onClick={() => applyExample(prompt)}
              >
                {prompt}
              </button>
            ))}
          </div>
        </section>
      </main>
    </div>
  );
}
