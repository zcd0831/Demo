import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 开发时把 /api 与 /preview 代理到本地后端；部署时由同源反向代理接管。
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on("proxyRes", (proxyRes, _req, res) => {
            // Node 在首次写入前不会发出响应头；SSE 没有事件时没有数据可写，
            // 浏览器的 EventSource 会一直停在连接中（onopen 不触发）。
            // 等 http-proxy 拷贝完状态码与响应头后立即 flush，尽早建立连接。
            const contentType = proxyRes.headers["content-type"];
            if (
              typeof contentType === "string" &&
              contentType.startsWith("text/event-stream")
            ) {
              process.nextTick(() => res.flushHeaders());
            }
          });
        },
      },
      "/preview": "http://127.0.0.1:8000",
    },
  },
});
