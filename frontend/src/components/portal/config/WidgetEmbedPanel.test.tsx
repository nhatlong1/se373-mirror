import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { portalConfigService } from "@/services/portalConfigService";
import { WidgetEmbedPanel } from "./WidgetEmbedPanel";

describe("WidgetEmbedPanel accessibility", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("exposes programmatic labels for domain inputs and links domainError via role=alert, aria-invalid, and aria-describedby", async () => {
    vi.spyOn(portalConfigService, "getWidget").mockResolvedValue({
      workspace_id: "ws-1",
      public_key: "pk_test_123",
      allowed_domains: ["example.com"],
    });

    render(<WidgetEmbedPanel workspaceId="ws-1" />);

    const domainInput = await screen.findByLabelText("Thêm tên miền được phép nhúng");
    const testDomainInput = screen.getByLabelText("Kiểm tra một tên miền");

    expect(domainInput.id).toBeTruthy();
    expect(testDomainInput.id).toBeTruthy();
    expect(domainInput).not.toHaveAttribute("aria-invalid");

    // Submit invalid domain with wildcard '*'
    fireEvent.change(domainInput, { target: { value: "*.example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "+ Thêm" }));

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(/Chỉ gồm a-z/);
    expect(domainInput).toHaveAttribute("aria-invalid", "true");
    expect(domainInput).toHaveAttribute("aria-describedby", alert.id);
  });
});
