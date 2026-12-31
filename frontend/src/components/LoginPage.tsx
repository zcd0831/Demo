import { useState, type FormEvent } from "react";

import { login } from "../api";
import { BrandMark } from "./BrandMark";

type Props = {
  onLoggedIn: () => void;
};

export function LoginPage({ onLoggedIn }: Props) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    if (password.length === 0) {
      setError("请输入口令。");
      return;
    }

    setBusy(true);
    setError(null);
    try {
      await login(password);
      onLoggedIn();
    } catch (err) {
      setError(err instanceof Error ? err.message : "登录失败，请稍后重试。");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login-page">
      <section className="login-card" aria-labelledby="login-title">
        <p className="login-kicker">
          <BrandMark className="login-brand-mark" />
          <span>网页小游戏制作工作台</span>
        </p>
        <h1 id="login-title" className="login-title">
          小游戏工坊
        </h1>
        <p className="login-subtitle">/ Game Agent</p>
        <p className="login-description">
          输入口令，开始用中文把想法变成可以直接试玩的小游戏。
        </p>

        <form className="login-form" onSubmit={handleSubmit} noValidate>
          <label className="field-label" htmlFor="password">
            口令
          </label>
          <input
            id="password"
            name="password"
            type="password"
            className="text-input"
            placeholder="请输入口令"
            autoComplete="current-password"
            autoFocus
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? "login-error" : undefined}
          />
          {error ? (
            <p id="login-error" className="form-error" role="alert">
              {error}
            </p>
          ) : null}
          <button type="submit" className="primary-button login-submit" disabled={busy}>
            {busy ? "正在登录…" : "登录"}
          </button>
        </form>

        <p className="login-footnote">登录状态会在此设备上保留 7 天。</p>
      </section>
    </main>
  );
}
