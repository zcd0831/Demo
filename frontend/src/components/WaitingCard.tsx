import { memo, useEffect, useState } from "react";

import type { WaitingTimelineItem } from "../waiting";

function elapsedSeconds(startedAt: number, now: number): number {
  return Math.max(0, Math.floor((now - startedAt) / 1000));
}

/**
 * 首字前等待占位。计时器只在这个组件内部按秒重渲染，不会带动整条时间线。
 * 缺少 startedAt 的旧事件降级为不显示已等待秒数。
 */
export const WaitingCard = memo(function WaitingCard({
  item,
}: {
  item: WaitingTimelineItem;
}) {
  const [now, setNow] = useState(() => Date.now());
  const { startedAt } = item;

  useEffect(() => {
    if (startedAt === null) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [startedAt]);

  return (
    <div className="waiting-card" role="status" aria-live="polite">
      <span className="waiting-badge">准备中</span>
      <span className="waiting-text">
        Agent 正在准备本轮内容
        {startedAt === null
          ? "…"
          : `，已等待 ${elapsedSeconds(startedAt, now)} 秒…`}
      </span>
    </div>
  );
});
