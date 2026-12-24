import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

const mockHeadersMap = new Map<string, string>();

vi.mock("next/headers", () => ({
  headers: vi.fn(async () => ({
    get: (key: string) => mockHeadersMap.get(key.toLowerCase()) ?? null,
  })),
}));

vi.mock("@/components/widget/ChatWidget", () => ({
  ChatWidget: ({ workspaceId }: { workspaceId?: string }) => (
    <div className="bizcare-widget" data-testid="chat-widget">
      ChatWidget:{workspaceId}
    </div>
  ),
}));

import WidgetRoutePage from "./page";

describe("WidgetRoutePage (/widget)", () => {
  afterEach(() => {
    mockHeadersMap.clear();
    vi.restoreAllMocks();
  });

  it("blocks spoofed host_domain when Referer header is untrusted", async () => {
    mockHeadersMap.set("referer", "https://untrusted.example/embed");

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          error: { detail: "Tên miền 'untrusted.example' không nằm trong danh sách được phép nhúng" },
        }),
        { status: 403, headers: { "Content-Type": "application/json" } }
      )
    );

    const ui = await WidgetRoutePage({
      searchParams: Promise.resolve({
        workspace_id: "test-tenant",
        public_key: "pk_test_verify_key",
        host_domain: "allowed.example.com",
      }),
    });
    const { container } = render(ui);

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(String(fetchSpy.mock.calls[0][0])).toContain("domain=untrusted.example");
    expect(screen.queryByTestId("chat-widget")).toBeNull();
    expect(container.innerHTML).not.toContain("bizcare-widget");
    expect(screen.getByText("Nhúng Widget bị Từ chối (403)")).toBeInTheDocument();
  });

  it("renders ChatWidget when Referer and public_key are authorized", async () => {
    mockHeadersMap.set("referer", "https://allowed.example.com/page");

    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          workspace_id: "test-tenant",
          public_key: "pk_test_verify_key",
          allowed: true,
          allowed_domains: ["allowed.example.com"],
          profile: { brand_name: "Test Tenant" },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );

    const ui = await WidgetRoutePage({
      searchParams: Promise.resolve({
        workspace_id: "test-tenant",
        public_key: "pk_test_verify_key",
        host_domain: "allowed.example.com",
      }),
    });
    render(ui);

    expect(screen.getByTestId("chat-widget")).toHaveTextContent("ChatWidget:test-tenant");
  });
});
