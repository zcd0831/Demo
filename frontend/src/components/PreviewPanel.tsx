export function PreviewPanel() {
  return (
    <div className="panel-body preview-layout">
      <header className="panel-heading">
        <h2>游戏预览</h2>
        <div className="preview-actions">
          <button type="button" className="small-button" disabled title="生成游戏后可用">
            刷新
          </button>
          <button
            type="button"
            className="small-button"
            disabled
            title="生成游戏后可用"
          >
            新窗口打开
          </button>
        </div>
      </header>

      <div className="preview-canvas">
        <div className="empty-state" role="region" aria-label="游戏预览占位">
          <p className="empty-title">还没有可预览的游戏</p>
          <p className="empty-hint">生成完成的小游戏会显示在这里，可以直接试玩。</p>
        </div>
      </div>
    </div>
  );
}
