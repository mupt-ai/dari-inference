import { resolve } from "node:path";
import { defineConfig } from "vite";

export default defineConfig({
  build: {
    rollupOptions: {
      input: {
        explorer: resolve(__dirname, "index.html"),
        embed: resolve(__dirname, "embed.html"),
        "dari-cache-cost-widget": resolve(__dirname, "src/widget.ts")
      },
      output: {
        entryFileNames: "assets/[name].js",
        chunkFileNames: "assets/[name].js",
        assetFileNames: "assets/[name][extname]"
      }
    }
  }
});
