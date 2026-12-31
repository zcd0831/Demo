import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// 前端测试的唯一 seam 在 App 根组件：渲染整个应用，只在 fetch / EventSource
// 的 HTTP 与事件流边界使用内存假实现，其余交互都走真实 DOM 与浏览器存储。
export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
  },
});
