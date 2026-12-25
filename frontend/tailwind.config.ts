import type { Config } from "tailwindcss";

/**
 * BizCare theme — clean modern SaaS.
 *
 * Colours are routed through CSS custom properties defined in globals.css so
 * one Tailwind class (`bg-surface`, `text-ink`, `text-accent`) follows the
 * light/dark system preference without a `dark:` twin at every call-site.
 */
const config: Config = {
  content: [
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
        // Semantic tokens with <alpha-value> so Tailwind opacity modifiers (/80, /[0.08], etc.) always compile to valid CSS
        canvas: "rgb(var(--surface-canvas-rgb) / <alpha-value>)",
        surface: {
          DEFAULT: "rgb(var(--surface-rgb) / <alpha-value>)",
          subtle: "rgb(var(--surface-subtle-rgb) / <alpha-value>)",
          elevated: "rgb(var(--surface-elevated-rgb) / <alpha-value>)",
        },
        hairline: "rgb(var(--border-hairline-rgb) / <alpha-value>)",
        edge: "rgb(var(--border-strong-rgb) / <alpha-value>)",
        edgeHair: "rgb(var(--border-hairline-rgb) / <alpha-value>)",
        edgeStrong: "rgb(var(--border-strong-rgb) / <alpha-value>)",
        edgeControl: "rgb(var(--border-control-rgb) / <alpha-value>)",
        focusRing: "rgb(var(--focus-ring-rgb) / <alpha-value>)",
        ink: {
          DEFAULT: "rgb(var(--text-primary-rgb) / <alpha-value>)",
          soft: "rgb(var(--text-secondary-rgb) / <alpha-value>)",
          mute: "rgb(var(--text-muted-rgb) / <alpha-value>)",
        },
        // Clean modern blue — the single interactive accent
        accent: {
          DEFAULT: "rgb(var(--accent-rgb) / <alpha-value>)",
          hover: "rgb(var(--accent-hover-rgb) / <alpha-value>)",
          ink: "rgb(var(--accent-ink-rgb) / <alpha-value>)",
          soft: "var(--accent-soft)",
          600: "#2563EB",
        },
        status: {
          urgent: "rgb(var(--status-urgent-rgb) / <alpha-value>)",
          high: "rgb(var(--status-high-rgb) / <alpha-value>)",
          success: "rgb(var(--status-success-rgb) / <alpha-value>)",
          info: "rgb(var(--status-info-rgb) / <alpha-value>)",
          neutral: "rgb(var(--status-neutral-rgb) / <alpha-value>)",
        },
      },
      ringColor: {
        DEFAULT: "var(--focus-ring)",
        accent: "rgb(var(--focus-ring-rgb) / <alpha-value>)",
        focus: "rgb(var(--focus-ring-rgb) / <alpha-value>)",
      },
      ringOffsetColor: {
        surface: "var(--surface)",
        canvas: "var(--surface-canvas)",
      },
      boxShadow: {
        // Crisp slate lifts — no warm tint, no coloured glow.
        card: "0 1px 2px rgba(15,23,42,0.05), 0 4px 12px -6px rgba(15,23,42,0.08)",
        lift: "0 1px 2px rgba(15,23,42,0.06)",
        // Theme-aware popover shadow (solid in dark mode via CSS variable).
        popover: "var(--shadow-popover)",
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
      },
      animation: {
        enter: "enter 240ms cubic-bezier(0.22,1,0.36,1) both",
        popover: "popover 220ms cubic-bezier(0.22,1,0.36,1) both",
        drawer: "drawer 280ms cubic-bezier(0.22,1,0.36,1) both",
        shimmer: "shimmer 1.6s linear infinite",
      },
    },
  },
  plugins: [],
};

export default config;
