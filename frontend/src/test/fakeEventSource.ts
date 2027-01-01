import type { TimelineEvent } from "../api";

/**
 * EventSource 的浏览器边界替代品：模拟连接成功并在下一微任务触发 onopen，
 * 让工作台进入 ready 状态。onmessage / onerror 保留给 useGameStream 挂接；
 * 测试用 push 在连接建立后推送实时事件，模拟后端 SSE。
 */
export class FakeEventSource {
  /** 当前测试里创建过的所有事件流，便于按游戏找到对应连接。 */
  static instances: FakeEventSource[] = [];

  static reset(): void {
    FakeEventSource.instances = [];
  }

  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  readonly url: string;

  private closed = false;

  constructor(url: string | URL) {
    this.url = String(url);
    FakeEventSource.instances.push(this);
    queueMicrotask(() => {
      if (this.closed) return;
      this.onopen?.(new Event("open"));
    });
  }

  /** 模拟后端推送一条实时事件。 */
  push(event: TimelineEvent): void {
    if (this.closed) return;
    this.onmessage?.(
      new MessageEvent("message", { data: JSON.stringify(event) }),
    );
  }

  close(): void {
    this.closed = true;
  }
}
