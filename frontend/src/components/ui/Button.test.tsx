import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Button, MIN_TARGET_SIZE_CLASSES, buttonClasses, iconTargetClasses } from "./Button";

describe("Button and buttonClasses", () => {
  it("applies matching outline button classes to a standalone link without nested buttons", () => {
    render(
      <div>
        <Button variant="outline">Nút mẫu</Button>
        <a href="/staff/inbox" className={buttonClasses({ variant: "outline" })}>
          Chuyển sang Hộp thư nhân viên
        </a>
      </div>
    );

    const btn = screen.getByRole("button", { name: "Nút mẫu" });
    const link = screen.getByRole("link", { name: "Chuyển sang Hộp thư nhân viên" });

    expect(link.className).toBe(btn.className);
    expect(link.querySelector("button")).toBeNull();
  });

  it("enforces 24x24px minimum target size via icon size variant and headless helpers (WCAG 2.2 SC 2.5.8)", () => {
    render(
      <div>
        <Button size="icon" variant="ghost" aria-label="Đóng">
          ×
        </Button>
        <button
          type="button"
          aria-label="Sao chép"
          className={iconTargetClasses("rounded-md text-[var(--w-ink-mute)]")}
        >
          c
        </button>
      </div>
    );

    const iconBtn = screen.getByRole("button", { name: "Đóng" });
    expect(iconBtn.className).toContain("min-h-6");
    expect(iconBtn.className).toContain("min-w-6");

    const widgetBtn = screen.getByRole("button", { name: "Sao chép" });
    expect(widgetBtn.className).toContain("min-h-6");
    expect(widgetBtn.className).toContain("min-w-6");
    expect(widgetBtn.className).not.toContain("bg-surface-subtle");
    expect(MIN_TARGET_SIZE_CLASSES).toBe("min-h-6 min-w-6");
  });
});
