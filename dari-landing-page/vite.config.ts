import { readFileSync } from "node:fs";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv, type Plugin } from "vite";

/** dari.dev/install.sh is the CLI's installer, read from the CLI at build time so the two never differ. */
const installScript: Plugin = {
  name: "dari-install-script",
  apply: "build",
  generateBundle() {
    this.emitFile({
      type: "asset",
      fileName: "install.sh",
      source: readFileSync(new URL("../dari/install.sh", import.meta.url)),
    });
  },
};

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "");
  const allowedHostsRaw =
    process.env.VITE_ALLOWED_HOSTS ?? env.VITE_ALLOWED_HOSTS ?? "";
  const allowedHosts = allowedHostsRaw
    .split(",")
    .map((host) => host.trim())
    .filter(Boolean);

  return {
    plugins: [react(), installScript],
    server: {
      host: "0.0.0.0",
      port: 5173,
      ...(allowedHosts.length > 0 ? { allowedHosts } : {}),
    },
    preview: {
      host: "0.0.0.0",
      ...(allowedHosts.length > 0 ? { allowedHosts } : {}),
    },
  };
});
