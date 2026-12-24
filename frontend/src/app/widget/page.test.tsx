import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { UI_TEXT } from "@/config/constants";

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
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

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
    render(ui);

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(String(fetchSpy.mock.calls[0][0])).toContain("domain=untrusted.example");
    expect(screen.queryByTestId("chat-widget")).toBeNull();

    // Starts minimized as launcher; no raw 403, public key, or workspace ID in visible UI
    const launcher = screen.getByRole("button", { name: UI_TEXT.OPEN_CHAT });
    expect(launcher).toBeInTheDocument();
    expect(screen.queryByText(/403/)).toBeNull();
    expect(screen.queryByText(/test-tenant/)).toBeNull();
    expect(screen.queryByText(/pk_test_verify_key/)).toBeNull();

    // Developer diagnostics emitted once via console.warn
    expect(warnSpy).toHaveBeenCalledTimes(1);
    expect(warnSpy.mock.calls[0][0]).toContain("status=403");
    expect(warnSpy.mock.calls[0][0]).toContain("host_domain=untrusted.example");
    expect(warnSpy.mock.calls[0][0]).toContain(
      "Tên miền 'untrusted.example' không nằm trong danh sách được phép nhúng"
    );

    // Clicking launcher opens plain-language Vietnamese fallback card
    fireEvent.click(launcher);
    expect(screen.getByText(UI_TEXT.BLOCKED_TITLE)).toBeInTheDocument();
    expect(screen.getByText(UI_TEXT.BLOCKED_DETAIL)).toBeInTheDocument();
    expect(screen.queryByText(/403/)).toBeNull();
    expect(screen.queryByText(/test-tenant/)).toBeNull();
  });

  it("hides 401 status code from UI and logs structured console.warn on invalid public_key", async () => {
    mockHeadersMap.set("referer", "https://allowed.example.com/shop");
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          error: { detail: "Public key không khớp với workspace." },
        }),
        { status: 401, headers: { "Content-Type": "application/json" } }
      )
    );

    const ui = await WidgetRoutePage({
      searchParams: Promise.resolve({
        workspace_id: "test-tenant",
        public_key: "pk_invalid_999",
        host_domain: "allowed.example.com",
      }),
    });
    render(ui);

    expect(screen.queryByTestId("chat-widget")).toBeNull();
    expect(warnSpy).toHaveBeenCalledTimes(1);
    expect(warnSpy.mock.calls[0][0]).toContain("status=401");
    expect(warnSpy.mock.calls[0][0]).toContain("host_domain=allowed.example.com");
    expect(warnSpy.mock.calls[0][0]).toContain("Public key không khớp với workspace.");

    fireEvent.click(screen.getByRole("button", { name: UI_TEXT.OPEN_CHAT }));
    expect(screen.getByText(UI_TEXT.BLOCKED_TITLE)).toBeInTheDocument();
    expect(screen.queryByText(/401/)).toBeNull();
    expect(screen.queryByText(/pk_invalid_999/)).toBeNull();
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
