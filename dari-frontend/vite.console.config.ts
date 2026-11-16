import path from "node:path";
import { defineConfig, mergeConfig } from "vite";

import app from "./vite.config";

// The developer console (console.dari.dev): its own page and bundle over the
// app's sources, public files, and API proxies.
export default defineConfig((env) =>
  mergeConfig(app(env), {
    root: path.resolve(__dirname, "console"),
    envDir: __dirname,
    publicDir: path.resolve(__dirname, "public"),
    build: {
      outDir: path.resolve(__dirname, "dist-console"),
      emptyOutDir: true,
    },
    server: {
      port: 5174,
      fs: { allow: [__dirname] },
    },
  }),
);
