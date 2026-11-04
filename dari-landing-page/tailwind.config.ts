import type { Config } from "tailwindcss";

export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        background: "#141415",
        foreground: "#ededed",
        card: "#19191a",
        muted: { DEFAULT: "#1d1d1f", foreground: "#b9b9bd" },
        border: "#2a2a2c",
        brand: { DEFAULT: "#8ee6bd", dark: "#3e6d59" },
      },
      fontFamily: {
        sans: ["Geist", "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ["Geist Mono", "ui-monospace", "monospace"],
      },
    },
  },
  plugins: [],
} satisfies Config;
