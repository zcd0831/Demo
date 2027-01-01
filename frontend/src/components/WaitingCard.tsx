import { memo } from "react";

import { useElapsedSeconds } from "../useElapsedSeconds";
import type { WaitingTimelineItem } from "../waiting";

/**
 * 首字前等待占位。计时器只在这个组件内部按秒重渲染，不会带动整条时间线。
 * 缺少 startedAt 的旧事件降级为不显示已等待秒数。
 */
export const WaitingCard = memo(function WaitingCard({
  item,
}: {
  item: WaitingTimelineItem;
}) {
  const elapsedSeconds = useElapsedSeconds(item.startedAt);

  return (
    <div className="waiting-card">
      {/* live region 只放在静态徽标上：每秒变化的秒数文本不会被读屏逐条播报。 */}
      <span className="waiting-badge" role="status" aria-live="polite">
        准备中
      </span>
      <span className="waiting-text">
        Agent 正在准备本轮内容
        {elapsedSeconds === null ? "…" : `，已等待 ${elapsedSeconds} 秒…`}
      </span>
    </div>
  );
});
