import { useRef, useState, type FormEvent } from "react";

import { createGame, sendMessage } from "../api";
import { messageOf } from "../errors";

type Props = {
  /** 游戏与首条消息都创建成功后，把要选中的游戏交给工作台。 */
  onGameCreated: (gameId: string) => void;
};

export function HomePage({ onGameCreated }: Props) {
  const [idea, setIdea] = useState("");
  const [error, setError] = useState<string | null>(null);
  const submittingRef = useRef(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submittingRef.current) return;
    const content = idea.trim();
    if (!content) return;

    submittingRef.current = true;
    setError(null);
    try {
      // 首屏提交是一次连续动作：先建游戏，再把想法作为第一条消息发出去，
      // 只有两步都成功才进入工作台。
      const game = await createGame();
      await sendMessage(game.id, content);
      onGameCreated(game.id);
    } catch (err) {
      setError(messageOf(err, "创建游戏失败，请稍后重试。"));
    } finally {
      submittingRef.current = false;
    }
  }

  return (
    <main className="home-page">
      <section className="home-hero" aria-labelledby="home-title">
        <h1 id="home-title" className="home-title">
          用对话，做出可玩的小游戏
        </h1>
        <p className="home-subtitle">
          描述你的想法，Agent 写好代码后可以直接试玩
        </p>

        <form className="home-composer" onSubmit={handleSubmit} noValidate>
          <textarea
            className="home-input"
            rows={5}
            aria-label="描述你想做的网页小游戏"
            placeholder="描述你想做的网页小游戏……"
            value={idea}
            autoFocus
            onChange={(event) => setIdea(event.target.value)}
          />
          {error ? (
            <p className="form-error home-error" role="alert">
              {error}
            </p>
          ) : null}
          <div className="home-composer-footer">
            <button type="submit" className="primary-button home-start-button">
              开始
              <span aria-hidden="true"> →</span>
            </button>
          </div>
        </form>
      </section>
    </main>
  );
}
