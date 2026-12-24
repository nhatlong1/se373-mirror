import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { TraceExplorerClient, TraceExplorerPanel } from "./TraceExplorerPanel";

const mockClient: TraceExplorerClient = {
  listTraces: vi.fn().mockResolvedValue({
    total: 2,
    runs: [
      {
        run_id: "run-1",
        conversation_id: "conv-1",
        workspace_id: "ws-1",
        channel: "widget",
        status: "success",
        timestamp: "2026-01-12T10:00:00Z",
        input_preview: "Cho hỏi giờ mở cửa?",
        reply_preview: "Cửa hàng mở từ 8h đến 21h.",
        latency_ms: 420,
        total_tokens: 180,
        estimated_cost_usd: 0.0012,
        flags: [],
      },
      {
        run_id: "run-2",
        conversation_id: "conv-2",
        workspace_id: "ws-1",
        channel: "messenger",
        status: "success",
        timestamp: "2026-01-12T11:00:00Z",
        input_preview: "Có giao hàng hỏa tốc không?",
        reply_preview: "Có giao hỏa tốc trong 2 giờ.",
        latency_ms: 510,
        total_tokens: 210,
        estimated_cost_usd: 0.0015,
        flags: [],
      },
    ],
  }),
  getTrace: vi.fn(),
};

describe("TraceExplorerPanel", () => {
  it("preserves native tr semantics and toggles conversation expansion via inner button", async () => {
    render(<TraceExplorerPanel workspaceId="ws-1" client={mockClient} />);

    await waitFor(() => {
      expect(screen.getByText("Cho hỏi giờ mở cửa?")).toBeInTheDocument();
    });

    const toggleButton = screen.getByRole("button", {
      name: /Mở rộng hội thoại: Cho hỏi giờ mở cửa\?/i,
    });
    expect(toggleButton.tagName).toBe("BUTTON");
    expect(toggleButton).toHaveAttribute("aria-expanded", "false");

    const row = toggleButton.closest("tr");
    expect(row).not.toBeNull();
    expect(row).not.toHaveAttribute("role");
    expect(row).not.toHaveAttribute("tabindex");
    expect(row).not.toHaveAttribute("aria-expanded");

    fireEvent.click(toggleButton);

    expect(toggleButton).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText(/Cửa hàng mở từ 8h đến 21h\./i)).toBeInTheDocument();

    fireEvent.click(toggleButton);
    expect(toggleButton).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText(/Cửa hàng mở từ 8h đến 21h\./i)).not.toBeInTheDocument();
  });
});
