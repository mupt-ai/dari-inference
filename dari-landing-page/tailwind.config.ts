import type { Config } from "tailwindcss";

export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        background: "#09100f",
        foreground: "#eef4ed",
        card: "#111d1a",
        muted: { DEFAULT: "#16231f", foreground: "#9caca5" },
        border: "#263631",
        brand: { DEFAULT: "#8ee6bd", dark: "#3e6d59" },
      },
      fontFamily: {
        sans: ["Manrope", "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ["DM Mono", "ui-monospace", "monospace"],
      },
    },
  },
  plugins: [],
} satisfies Config;
