import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// В разработке API проксируется на сервер портала (PORTAL_API, по умолчанию localhost:8000).
const api = process.env.PORTAL_API || "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: api, changeOrigin: true, ws: true },
      "/manifest.webmanifest": { target: api, changeOrigin: true },
    },
  },
  build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 800 },
});
