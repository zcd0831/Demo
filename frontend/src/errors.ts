/** 把未知异常转成界面可显示的错误文案。 */
export function messageOf(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}
