import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: ["var(--font-sans)", "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ["var(--font-mono)", "ui-monospace", "SFMono-Regular", "monospace"],
      },
      colors: {
        brand: {
          50: "#eff6ff",
          100: "#dbeafe",
          500: "#3b82f6",
          600: "#2563eb",
          700: "#1d4ed8",
        },
        zinc: {
          850: "#1f1f23",
        },
        ink: {
          950: "#0B0C10",
          900: "#13151C",
          850: "#181B24",
        },
        paper: {
          50: "#F8F7F5",
        },
        accent: {
          500: "#6366F1",
          600: "#4F46E5",
          violet: "#8B5CF6",
        },
      },
      boxShadow: {
        glow: "0 8px 24px -6px rgba(99,102,241,0.45)",
        glass:
          "0 1px 2px rgba(15,23,42,0.04), 0 8px 24px -12px rgba(15,23,42,0.10)",
      },
      keyframes: {
        enter: {
          "0%": { opacity: "0", transform: "translateY(6px)" },
          "100%": { opacity: "1", transform: "translateY(0)" },
        },
        popover: {
          "0%": { opacity: "0", transform: "scale(.97) translateY(-4px)" },
          "100%": { opacity: "1", transform: "scale(1) translateY(0)" },
        },
        drawer: {
          "0%": { opacity: "0", transform: "translateX(16px)" },
          "100%": { opacity: "1", transform: "translateX(0)" },
        },
        shimmer: {
          "0%": { backgroundPosition: "-200% 0" },
          "100%": { backgroundPosition: "200% 0" },
        },
        aurora: {
          "0%": { transform: "translate3d(-3%, -2%, 0) scale(1)" },
          "100%": { transform: "translate3d(3%, 2%, 0) scale(1.08)" },
        },
      },
      animation: {
        enter: "enter 240ms cubic-bezier(0.22,1,0.36,1) both",
        popover: "popover 220ms cubic-bezier(0.22,1,0.36,1) both",
        drawer: "drawer 280ms cubic-bezier(0.22,1,0.36,1) both",
        shimmer: "shimmer 1.6s linear infinite",
        aurora: "aurora 18s ease-in-out infinite alternate",
      },
    },
  },
  plugins: [],
};

export default config;
