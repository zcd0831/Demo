type Props = {
  /** 窄屏顶部下拉里不重复显示面板标题。 */
  compact?: boolean;
};

export function GameListPanel({ compact = false }: Props) {
  return (
    <div className="games-content">
      {compact ? null : (
        <header className="panel-heading">
          <h2>游戏列表</h2>
          <span className="count-badge" aria-label="游戏数量 0">
            0
          </span>
        </header>
      )}
      <div className="empty-state games-empty">
        <p className="empty-title">还没有游戏</p>
        <p className="empty-hint">新建游戏后，可以从这里切换和整理。</p>
      </div>
    </div>
  );
}
