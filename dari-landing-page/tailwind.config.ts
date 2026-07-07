import type { Config } from "tailwindcss";

export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        background: "hsl(30 6% 4%)",
        foreground: "hsl(30 8% 93%)",
        card: "hsl(30 5% 6%)",
        muted: {
          DEFAULT: "hsl(30 5% 8%)",
          foreground: "hsl(30 5% 60%)",
        },
        border: "hsl(30 5% 14%)",
        brand: {
          DEFAULT: "hsl(38 95% 55%)",
          dark: "hsl(32 70% 38%)",
        },
      },
      fontFamily: {
        sans: [
          "JetBrains Mono",
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "monospace",
        ],
        mono: [
          "JetBrains Mono",
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "monospace",
        ],
      },
    },
  },
  plugins: [],
} satisfies Config;
