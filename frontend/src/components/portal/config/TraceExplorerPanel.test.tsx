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

  it("sets aria-current='true' and a non-color left border cue on the selected trace run", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    const clientWithDetail: TraceExplorerClient = {
      listTraces: mockClient.listTraces,
      getTrace: vi.fn().mockResolvedValue({
        summary: {
          run_id: "run-1",
          conversation_id: "conv-1",
          channel: "widget",
          timestamp: "2026-01-12T10:00:00Z",
          handler: "uc02",
          use_cases: [],
          intent: "faq",
          status: "success",
          latency_ms: 420,
          total_tokens: 180,
          estimated_cost_usd: 0.0012,
          tool_calls_count: 0,
          uc08_verdict: null,
          staff_review: null,
          input_preview: "Cho hỏi giờ mở cửa?",
          reply_preview: "Cửa hàng mở từ 8h đến 21h.",
        },
        workspace_id: "ws-1",
        nodes: [],
        classification: null,
        retrieval: null,
        tool_calls: [],
        skills: [],
        reviewer: null,
        review: { uc08_verdict: null, staff_status: null, staff_reason: null, review_id: null },
        tokens: { total_tokens: 180, prompt_tokens: 100, completion_tokens: 80, estimated_cost_usd: 0.0012, sources: [] },
        memory: null,
        compaction: null,
        ticket_branch: [],
        money_guard: null,
        confirmations: [],
        errors: [],
        input_message: "Cho hỏi giờ mở cửa?",
        final_response: "Cửa hàng mở từ 8h đến 21h.",
        raw: [],
      }),
    };

    render(<TraceExplorerPanel workspaceId="ws-1" client={clientWithDetail} />);

    await waitFor(() => {
      expect(screen.getByText("Cho hỏi giờ mở cửa?")).toBeInTheDocument();
    });

    fireEvent.click(
      screen.getByRole("button", { name: /Mở rộng hội thoại: Cho hỏi giờ mở cửa\?/i })
    );

    const runButton = screen.getByRole("button", { name: /Cửa hàng mở từ 8h đến 21h\./i });
    expect(runButton).not.toHaveAttribute("aria-current");
    expect(runButton.className).toContain("border-transparent");

    fireEvent.click(runButton);

    await waitFor(() => {
      expect(runButton).toHaveAttribute("aria-current", "true");
    });
    expect(runButton.className).toContain("border-l-2");
    expect(runButton.className).toContain("border-accent");
    await waitFor(() => {
      expect(clientWithDetail.getTrace).toHaveBeenCalledWith("ws-1", "run-1");
    });
  });

  it("exposes a programmatic label on the trace search input", async () => {
    render(<TraceExplorerPanel workspaceId="ws-1" client={mockClient} />);

    const searchInput = await screen.findByLabelText("Tìm hội thoại, nội dung khách hỏi");
    expect(searchInput.tagName).toBe("INPUT");
  });

  it("hides LoadingRow on list load failure and reloads when clicking retry", async () => {
    const failingClient: TraceExplorerClient = {
      listTraces: vi
        .fn()
        .mockRejectedValueOnce(new Error("Không tải được danh sách trace"))
        .mockResolvedValueOnce({
          total: 1,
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
          ],
        }),
      getTrace: vi.fn(),
    };

    const { container } = render(<TraceExplorerPanel workspaceId="ws-1" client={failingClient} />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Không tải được danh sách trace");
    expect(container.querySelector('[aria-label="Đang tải..."]')).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));

    expect((await screen.findAllByText("Cho hỏi giờ mở cửa?")).length).toBeGreaterThan(0);
    expect(failingClient.listTraces).toHaveBeenCalledTimes(2);
  });

  it("offers a one-click filter reset button on empty filtered search results", async () => {
    const filterClient: TraceExplorerClient = {
      listTraces: vi.fn().mockImplementation(async (_ws, params) => {
        if (params.q === "khong-ton-tai") {
          return { total: 0, runs: [] };
        }
        return {
          total: 1,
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
          ],
        };
      }),
      getTrace: vi.fn(),
    };

    render(<TraceExplorerPanel workspaceId="ws-1" client={filterClient} />);
    await screen.findAllByText("Cho hỏi giờ mở cửa?");

    const searchInput = screen.getByLabelText("Tìm hội thoại, nội dung khách hỏi");
    fireEvent.change(searchInput, { target: { value: "khong-ton-tai" } });
    fireEvent.click(screen.getByRole("button", { name: "Tìm" }));

    expect(await screen.findByText("Chưa có hội thoại nào khớp.")).toBeInTheDocument();
    const resetBtn = screen.getByRole("button", { name: "Xóa bộ lọc" });
    fireEvent.click(resetBtn);

    expect((await screen.findAllByText("Cho hỏi giờ mở cửa?")).length).toBeGreaterThan(0);
    expect(searchInput).toHaveValue("");
  });

  it("renders ErrorRetryState on detailError and retries getTrace on click", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    const detailFailClient: TraceExplorerClient = {
      listTraces: mockClient.listTraces,
      getTrace: vi
        .fn()
        .mockRejectedValueOnce(new Error("Lỗi tải chi tiết trace"))
        .mockResolvedValueOnce({
          summary: {
            run_id: "run-1",
            conversation_id: "conv-1",
            channel: "widget",
            timestamp: "2026-01-12T10:00:00Z",
            handler: "uc02",
            use_cases: [],
            intent: "faq",
            status: "success",
            latency_ms: 420,
            total_tokens: 180,
            estimated_cost_usd: 0.0012,
            tool_calls_count: 0,
            uc08_verdict: null,
            staff_review: null,
            input_preview: "Cho hỏi giờ mở cửa?",
            reply_preview: "Cửa hàng mở từ 8h đến 21h.",
          },
          workspace_id: "ws-1",
          nodes: [],
          classification: null,
          retrieval: null,
          tool_calls: [],
          skills: [],
          reviewer: null,
          review: { uc08_verdict: null, staff_status: null, staff_reason: null, review_id: null },
          tokens: { total_tokens: 180, prompt_tokens: 100, completion_tokens: 80, estimated_cost_usd: 0.0012, sources: [] },
          memory: null,
          compaction: null,
          ticket_branch: [],
          money_guard: null,
          confirmations: [],
          errors: [],
          input_message: "Cho hỏi giờ mở cửa?",
          final_response: "Cửa hàng mở từ 8h đến 21h.",
          raw: [],
        }),
    };

    render(<TraceExplorerPanel workspaceId="ws-1" client={detailFailClient} />);
    await screen.findByText("Cho hỏi giờ mở cửa?");

    fireEvent.click(
      screen.getByRole("button", { name: /Mở rộng hội thoại: Cho hỏi giờ mở cửa\?/i })
    );
    fireEvent.click(screen.getByRole("button", { name: /Cửa hàng mở từ 8h đến 21h\./i }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Lỗi tải chi tiết trace");
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));

    await waitFor(() => {
      expect(detailFailClient.getTrace).toHaveBeenCalledTimes(2);
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
