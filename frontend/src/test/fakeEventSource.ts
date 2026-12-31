/**
 * EventSource 的浏览器边界替代品。测试只关心应用是否建立事件流连接，
 * 以及连接成功后工作台能否进入 ready 状态；后端真实推送由后端测试覆盖。
 */
export class FakeEventSource {
  static instances: FakeEventSource[] = [];

  static reset(): void {
    FakeEventSource.instances = [];
  }

  readonly url: string;
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  readyState = 0;

  private closed = false;

  constructor(url: string | URL) {
    this.url = String(url);
    FakeEventSource.instances.push(this);
    queueMicrotask(() => {
      if (this.closed) return;
      this.readyState = 1;
      this.onopen?.(new Event("open"));
    });
  }

  emit(event: unknown): void {
    if (this.closed) return;
    this.onmessage?.(
      new MessageEvent("message", { data: JSON.stringify(event) }),
    );
  }

  close(): void {
    this.closed = true;
    this.readyState = 2;
  }
}
