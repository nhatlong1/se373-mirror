import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Spinner } from "./Spinner";

describe("Spinner", () => {
  it("exposes role='status' and Vietnamese default aria-label='Đang tải...'", () => {
    render(<Spinner />);
    const spinner = screen.getByRole("status");
    expect(spinner).toHaveAttribute("aria-label", "Đang tải...");
  });

  it("supports a custom Vietnamese accessible label", () => {
    render(<Spinner size="lg" label="Đang đồng bộ dữ liệu..." />);
    const spinner = screen.getByRole("status");
    expect(spinner).toHaveAttribute("aria-label", "Đang đồng bộ dữ liệu...");
  });

  it("exposes aria-hidden='true' without role='status' when decorative is true", () => {
    const { container } = render(<Spinner decorative />);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    const el = container.firstElementChild;
    expect(el).toHaveAttribute("aria-hidden", "true");
    expect(el).not.toHaveAttribute("aria-label");
  });
});
