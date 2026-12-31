/** run 终态事件类型；与后端 runs.py 的 TERMINAL_EVENT_TYPES 保持一致。 */
export const TERMINAL_RUN_EVENT_TYPES = [
  "run.finished",
  "run.failed",
  "run.cancelled",
] as const;

const TERMINAL_RUN_EVENT_TYPE_SET: ReadonlySet<string> = new Set(
  TERMINAL_RUN_EVENT_TYPES,
);

export function isTerminalRunEventType(type: string): boolean {
  return TERMINAL_RUN_EVENT_TYPE_SET.has(type);
}
