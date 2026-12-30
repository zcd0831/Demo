import { useEffect, useState } from "react";

type Props = {
  gameId: string | null;
  hasPreview: boolean;
  /** 每轮正常结束后递增，触发 iframe 重新加载。 */
  refreshKey: number;
};

export function PreviewPanel({ gameId, hasPreview, refreshKey }: Props) {
  const [manualKey, setManualKey] = useState(0);

  useEffect(() => {
    setManualKey(0);
  }, [gameId]);

  const canPreview = Boolean(gameId && hasPreview);
  const previewBase = gameId
    ? `/preview/${encodeURIComponent(gameId)}/`
    : "";
  const iframeKey = `${gameId ?? "none"}-${refreshKey}-${manualKey}`;
  const iframeSrc = canPreview
    ? `${previewBase}?v=${refreshKey}-${manualKey}`
    : "";

  return (
    <div className="panel-body preview-layout">
      <header className="panel-heading">
        <h2>游戏预览</h2>
        <div className="preview-actions">
          <button
            type="button"
            className="small-button"
            disabled={!canPreview}
            title={canPreview ? "重新加载预览" : "生成游戏后可用"}
            onClick={() => setManualKey((value) => value + 1)}
          >
            刷新
          </button>
          {canPreview ? (
            <a
              className="small-button preview-open-link"
              href={previewBase}
              target="_blank"
              rel="noopener noreferrer"
            >
              新窗口打开
            </a>
          ) : (
            <button
              type="button"
              className="small-button"
              disabled
              title="生成游戏后可用"
            >
              新窗口打开
            </button>
          )}
        </div>
      </header>

      <div className={`preview-canvas${canPreview ? " is-filled" : ""}`}>
        {canPreview ? (
          <iframe
            key={iframeKey}
            className="preview-frame"
            src={iframeSrc}
            title="游戏预览"
            sandbox="allow-scripts"
          />
        ) : (
          <div className="empty-state" role="region" aria-label="游戏预览占位">
            <p className="empty-title">还没有可预览的游戏</p>
            <p className="empty-hint">
              {gameId
                ? "生成完成后，小游戏会显示在这里，可以直接试玩。"
                : "选择或新建一个游戏，生成完成后可以在这里直接试玩。"}
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
