import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { LiveBanner } from "./LiveBanner";
import { SrLiveRegion } from "./SrLiveRegion";

describe("LiveBanner", () => {
  it("sets role='alert' and aria-atomic='true' for error tone", () => {
    render(<LiveBanner tone="error">Không thể lưu cấu hình</LiveBanner>);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Không thể lưu cấu hình");
    expect(alert).toHaveAttribute("aria-atomic", "true");
    expect(alert).not.toHaveAttribute("aria-live");
  });

  it.each(["success", "info", "warning"] as const)(
    "sets role='status' and aria-live='polite' for %s tone",
    (tone) => {
      render(<LiveBanner tone={tone}>Thông báo trạng thái</LiveBanner>);
      const status = screen.getByRole("status");
      expect(status).toHaveTextContent("Thông báo trạng thái");
      expect(status).toHaveAttribute("aria-live", "polite");
      expect(status).toHaveAttribute("aria-atomic", "true");
    }
  );
});

describe("SrLiveRegion", () => {
  it("stays mounted in the DOM when empty and announces polite updates", () => {
    const { rerender } = render(<SrLiveRegion message="" />);
    const region = screen.getByRole("status");
    expect(region).toBeInTheDocument();
    expect(region).toHaveClass("sr-only");
    expect(region).toHaveAttribute("aria-live", "polite");
    expect(region).toHaveAttribute("aria-atomic", "true");
    expect(region).toHaveTextContent("");

    rerender(<SrLiveRegion message="Đã sao chép tin nhắn" />);
    expect(region).toHaveTextContent("Đã sao chép tin nhắn");
  });
});
