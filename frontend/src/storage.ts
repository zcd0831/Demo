/**
 * 浏览器存储的安全访问：会话级存储用于刷新恢复停留页面，本地存储用于记住
 * 上次选中的游戏。存储被禁用、不可用或读写抛异常时都不能影响应用使用：
 * 读按“没有记录”处理，写和删静默失败。
 */
export type StorageKind = "session" | "local";

function storage(kind: StorageKind): Storage {
  return kind === "local" ? window.localStorage : window.sessionStorage;
}

export function readStoredValue(kind: StorageKind, key: string): string | null {
  try {
    return storage(kind).getItem(key);
  } catch {
    return null;
  }
}

export function writeStoredValue(
  kind: StorageKind,
  key: string,
  value: string,
): void {
  try {
    storage(kind).setItem(key, value);
  } catch {
    // 写不进去只是少一次刷新恢复，不影响当前导航。
  }
}

export function removeStoredValue(kind: StorageKind, key: string): void {
  try {
    storage(kind).removeItem(key);
  } catch {
    // 删不掉也只是少一次刷新恢复，不影响当前导航。
  }
}
