import path from "node:path";

import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "");
  const apiProxyTarget =
    env.VITE_ROUTING_API_PROXY_TARGET || "http://localhost:8080";
  const allowedHostsRaw =
    process.env.VITE_ALLOWED_HOSTS ?? env.VITE_ALLOWED_HOSTS ?? "";
  const allowedHosts = allowedHostsRaw
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean);

  return {
    plugins: [react()],
    resolve: {
      alias: {
        "@": path.resolve(__dirname, "./src"),
      },
    },
    server: {
      port: 5174,
      ...(allowedHosts.length > 0 ? { allowedHosts } : {}),
      proxy: {
        "/api/v1": {
          target: apiProxyTarget,
          changeOrigin: true,
        },
        "/v1": {
          target: apiProxyTarget,
          changeOrigin: true,
        },
      },
    },
  };
});
