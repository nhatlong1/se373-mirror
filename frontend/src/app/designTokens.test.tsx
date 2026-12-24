import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import React from "react";
import NotFound from "./not-found";
import { Button } from "@/components/ui/Button";

type Rgb = [number, number, number];

function parseHex(hex: string): Rgb {
  const clean = hex.trim().replace(/^#/, "");
  if (clean.length !== 6) {
    throw new Error(`Expected 6-digit hex color, got: ${hex}`);
  }
  return [
    parseInt(clean.slice(0, 2), 16),
    parseInt(clean.slice(2, 4), 16),
    parseInt(clean.slice(4, 6), 16),
  ];
}

function blendOver(fg: Rgb, bg: Rgb, alpha: number): Rgb {
  return [
    Math.round(fg[0] * alpha + bg[0] * (1 - alpha)),
    Math.round(fg[1] * alpha + bg[1] * (1 - alpha)),
    Math.round(fg[2] * alpha + bg[2] * (1 - alpha)),
  ];
}

function relativeLuminance([r, g, b]: Rgb): number {
  const channel = (v: number) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

function contrastRatio(c1: Rgb, c2: Rgb): number {
  const l1 = relativeLuminance(c1);
  const l2 = relativeLuminance(c2);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

function extractVars(block: string): Record<string, string> {
  const vars: Record<string, string> = {};
  const regex = /(--[a-z0-9-]+)\s*:\s*([^;]+);/gi;
  let match: RegExpExecArray | null;
  while ((match = regex.exec(block)) !== null) {
    vars[match[1]] = match[2].trim();
  }
  return vars;
}

const globalsPath = path.resolve(__dirname, "globals.css");
const globalsCss = fs.readFileSync(globalsPath, "utf-8");

const lightRootMatch = globalsCss.match(/:root\s*\{([\s\S]*?)\n\}/);
const darkMediaMatch = globalsCss.match(
  /@media\s*\(prefers-color-scheme:\s*dark\)\s*\{\s*:root\s*\{([\s\S]*?)\n\s*\}\s*\n\}/
);
const lightWidgetMatch = globalsCss.match(/\.bizcare-widget\s*\{([\s\S]*?)\n\}/);
const darkWidgetMatch = globalsCss.match(
  /\.bizcare-widget\[data-widget-theme="dark"\]\s*\{([\s\S]*?)\n\}/
);

const lightVars = extractVars(lightRootMatch?.[1] ?? "");
const darkVars = extractVars(darkMediaMatch?.[1] ?? "");
const lightWidgetVars = extractVars(lightWidgetMatch?.[1] ?? "");
const darkWidgetVars = extractVars(darkWidgetMatch?.[1] ?? "");

describe("WCAG 2.2 AA design tokens in globals.css", () => {
  it("keeps :root free of color-scheme and html, body transparent for widget iframe", () => {
    expect(lightRootMatch?.[1]).toBeTruthy();
    expect(darkMediaMatch?.[1]).toBeTruthy();
    expect(lightRootMatch?.[1]).not.toMatch(/color-scheme\s*:/);
    expect(darkMediaMatch?.[1]).not.toMatch(/color-scheme\s*:/);
    expect(globalsCss).toMatch(/html,\s*\nbody\s*\{[\s\S]*?background:\s*transparent;/);
  });

  it("meets >= 4.5:1 for light and dark text tokens (SC 1.4.3)", () => {
    const lightMuted = parseHex(lightVars["--text-muted"]);
    expect(contrastRatio(lightMuted, parseHex(lightVars["--surface-subtle"]))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(lightMuted, parseHex(lightVars["--surface"]))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(lightMuted, parseHex(lightVars["--surface-canvas"]))).toBeGreaterThanOrEqual(4.5);

    const darkMuted = parseHex(darkVars["--text-muted"]);
    expect(contrastRatio(darkMuted, parseHex(darkVars["--surface-subtle"]))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(darkMuted, parseHex(darkVars["--surface"]))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(darkMuted, parseHex(darkVars["--surface-elevated"]))).toBeGreaterThanOrEqual(4.5);

    // Primary button text (--on-accent) on --accent and --accent-hover
    expect(
      contrastRatio(parseHex(lightVars["--on-accent"]), parseHex(lightVars["--accent"]))
    ).toBeGreaterThanOrEqual(4.5);
    expect(
      contrastRatio(parseHex(darkVars["--on-accent"]), parseHex(darkVars["--accent"]))
    ).toBeGreaterThanOrEqual(4.5);
    expect(
      contrastRatio(parseHex(darkVars["--on-accent"]), parseHex(darkVars["--accent-hover"]))
    ).toBeGreaterThanOrEqual(4.5);
  });

  it("meets >= 4.5:1 for light and dark status badges on 10% tinted washes (SC 1.4.3)", () => {
    const statusKeys = ["--status-urgent", "--status-high", "--status-success", "--status-info"];
    for (const key of statusKeys) {
      const lightFg = parseHex(lightVars[key]);
      const lightOnSurface = blendOver(lightFg, parseHex(lightVars["--surface"]), 0.1);
      const lightOnSubtle = blendOver(lightFg, parseHex(lightVars["--surface-subtle"]), 0.1);
      expect(contrastRatio(lightFg, lightOnSurface)).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(lightFg, lightOnSubtle)).toBeGreaterThanOrEqual(4.5);

      const darkFg = parseHex(darkVars[key]);
      const darkOnSurface = blendOver(darkFg, parseHex(darkVars["--surface"]), 0.1);
      const darkOnSubtle = blendOver(darkFg, parseHex(darkVars["--surface-subtle"]), 0.1);
      expect(contrastRatio(darkFg, darkOnSurface)).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(darkFg, darkOnSubtle)).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("meets >= 4.5:1 for widget faint and placeholder ink in light and dark modes (SC 1.4.3)", () => {
    for (const key of ["--w-ink-faint", "--w-ink-placeholder"]) {
      const lightFg = parseHex(lightWidgetVars[key]);
      expect(contrastRatio(lightFg, parseHex(lightWidgetVars["--w-bg"]))).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(lightFg, parseHex(lightWidgetVars["--w-surface"]))).toBeGreaterThanOrEqual(4.5);

      const darkFg = parseHex(darkWidgetVars[key]);
      expect(contrastRatio(darkFg, parseHex(darkWidgetVars["--w-bg"]))).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(darkFg, parseHex(darkWidgetVars["--w-surface"]))).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("meets >= 3:1 for interactive control borders and focus rings (SC 1.4.11)", () => {
    // App control borders
    const lightBorder = parseHex(lightVars["--border-control"]);
    expect(contrastRatio(lightBorder, parseHex(lightVars["--surface"]))).toBeGreaterThanOrEqual(3.0);
    expect(contrastRatio(lightBorder, parseHex(lightVars["--surface-subtle"]))).toBeGreaterThanOrEqual(3.0);

    const darkBorder = parseHex(darkVars["--border-control"]);
    expect(contrastRatio(darkBorder, parseHex(darkVars["--surface"]))).toBeGreaterThanOrEqual(3.0);
    expect(contrastRatio(darkBorder, parseHex(darkVars["--surface-subtle"]))).toBeGreaterThanOrEqual(3.0);

    // Focus ring tokens
    const lightFocus = parseHex(lightVars["--focus-ring"]);
    expect(contrastRatio(lightFocus, parseHex(lightVars["--surface"]))).toBeGreaterThanOrEqual(3.0);
    expect(contrastRatio(lightFocus, parseHex(lightVars["--surface-subtle"]))).toBeGreaterThanOrEqual(3.0);

    const darkFocus = parseHex(darkVars["--focus-ring"]);
    expect(contrastRatio(darkFocus, parseHex(darkVars["--surface"]))).toBeGreaterThanOrEqual(3.0);
    expect(contrastRatio(darkFocus, parseHex(darkVars["--surface-subtle"]))).toBeGreaterThanOrEqual(3.0);

    // Widget input borders
    const lightWidgetBorder = parseHex(lightWidgetVars["--w-border-input"]);
    expect(contrastRatio(lightWidgetBorder, parseHex(lightWidgetVars["--w-surface"]))).toBeGreaterThanOrEqual(3.0);
    expect(contrastRatio(lightWidgetBorder, parseHex(lightWidgetVars["--w-bg"]))).toBeGreaterThanOrEqual(3.0);

    const darkWidgetBorder = parseHex(darkWidgetVars["--w-border-input"]);
    expect(contrastRatio(darkWidgetBorder, parseHex(darkWidgetVars["--w-surface"]))).toBeGreaterThanOrEqual(3.0);
    expect(contrastRatio(darkWidgetBorder, parseHex(darkWidgetVars["--w-bg"]))).toBeGreaterThanOrEqual(3.0);
  });

  it("defines opaque focus outline utilities with forced-colors preservation (SC 2.4.7)", () => {
    expect(globalsCss).toMatch(/\.bizcare-focus:focus-visible\s*\{[\s\S]*?outline:\s*2px solid var\(--focus-ring\);/);
    expect(globalsCss).toMatch(/@media\s*\(forced-colors:\s*active\)[\s\S]*?outline:\s*2px solid Highlight;/);
  });

  it("disables .bizcare-typing-dot animation under prefers-reduced-motion: reduce (SC 2.2.2 & 2.3.3)", () => {
    const reducedMotionMatch = globalsCss.match(
      /@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{([\s\S]*?)\n\}/
    );
    expect(reducedMotionMatch?.[1]).toBeTruthy();
    expect(reducedMotionMatch?.[1]).toMatch(/\.bizcare-typing-dot[\s\S]*?animation:\s*none\s*!important;/);
  });
});

describe("Semantic token usage in NotFound and Button", () => {
  it("renders NotFound with semantic muted-text token and recovery links instead of text-zinc-500", () => {
    render(<NotFound />);
    const subtitle = screen.getByText(/Đường dẫn có thể đã thay đổi hoặc không tồn tại/i);
    expect(subtitle.className).toContain("text-ink-mute");
    expect(subtitle.className).not.toContain("text-zinc-500");
    expect(screen.getByRole("link", { name: "Cổng doanh nghiệp" })).toHaveAttribute("href", "/portal");
    expect(screen.getByRole("link", { name: "Hộp thư hỗ trợ" })).toHaveAttribute("href", "/staff/inbox");
  });

  it("renders Button with bizcare-focus and without focus-visible:outline-none", () => {
    render(<Button variant="outline">Test</Button>);
    const btn = screen.getByRole("button", { name: "Test" });
    expect(btn.className).toContain("bizcare-focus");
    expect(btn.className).toContain("border-edgeControl");
    expect(btn.className).not.toContain("outline-none");
  });
});
