/**
 * EventSource 的浏览器边界替代品：模拟连接成功并在下一微任务触发 onopen，
 * 让工作台进入 ready 状态。onmessage / onerror 保留给 useGameStream 挂接；
 * 后端真实推送由后端测试覆盖。
 */
export class FakeEventSource {
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;

  private closed = false;

  constructor(_url: string | URL) {
    queueMicrotask(() => {
      if (this.closed) return;
      this.onopen?.(new Event("open"));
    });
  }

  close(): void {
    this.closed = true;
  }
}
