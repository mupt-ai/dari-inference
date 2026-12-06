import path from "node:path";
import { defineConfig, mergeConfig } from "vite";

import app from "./vite.config";

// The consumer app (link.dari.dev): its own page and bundle over the
// app's sources, public files, and API proxies.
export default defineConfig((env) =>
  mergeConfig(app(env), {
    root: path.resolve(__dirname, "link"),
    envDir: __dirname,
    publicDir: path.resolve(__dirname, "public"),
    build: {
      outDir: path.resolve(__dirname, "dist-link"),
      emptyOutDir: true,
    },
    server: {
      port: 5175,
      fs: { allow: [__dirname] },
    },
  }),
);
