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
      "/api": "http://127.0.0.1:8000",
      "/preview": "http://127.0.0.1:8000",
    },
  },
});
