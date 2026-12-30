export function ChatPanel() {
  return (
    <div className="panel-body chat-layout">
      <header className="panel-heading">
        <h2>对话</h2>
      </header>

      <div className="empty-state chat-empty">
        <p className="empty-title">还没有可对话的游戏</p>
        <p className="empty-hint">
          选择一个游戏后，在这里用中文描述你的想法，Agent 会帮你完成制作。
        </p>
      </div>

      <div className="composer" aria-label="消息输入区">
        <textarea
          className="composer-input"
          rows={3}
          placeholder="描述你想做的小游戏…"
          aria-label="消息输入"
          disabled
        />
        <div className="composer-footer">
          <span className="composer-hint">Enter 发送，Shift + Enter 换行</span>
          <button type="button" className="primary-button" disabled>
            发送
          </button>
        </div>
      </div>
    </div>
  );
}
