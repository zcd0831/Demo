import { useEffect, useState } from "react";

/**
 * 以墙钟为准，返回从 startedAt 起已经过的整秒数。
 * active 为 false 时停止按秒更新（保留当前显示值）；缺少开始时间时返回 null。
 * 计时状态留在调用方组件内部，不会带动整条时间线重新渲染。
 */
export function useElapsedSeconds(
  startedAt: number | null,
  active = true,
): number | null {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (startedAt === null || !active) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [startedAt, active]);

  if (startedAt === null) return null;
  return Math.max(0, Math.floor((now - startedAt) / 1000));
}
