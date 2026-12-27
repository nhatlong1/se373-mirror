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

  it("filters by use_case with friendly Vietnamese labels and passes limit up to 1000", async () => {
    const client: TraceExplorerClient = {
      listTraces: vi.fn().mockResolvedValue({
        workspace_id: "ws-1",
        total: 450,
        runs: [
          {
            run_id: "run-1",
            conversation_id: "conv-1",
            channel: "widget",
            handler: "uc03",
            use_cases: ["UC-03"],
            intent: "order_status",
            status: "success",
            timestamp: "2026-01-12T10:00:00Z",
            input_preview: "Kiểm tra đơn #123",
            reply_preview: "Đơn đang giao.",
            latency_ms: 420,
            total_tokens: 180,
            estimated_cost_usd: 0.0012,
            tool_calls_count: 1,
            uc08_verdict: "approve",
            staff_review: null,
            flags: [],
          },
        ],
      }),
      getTrace: vi.fn(),
    };

    render(<TraceExplorerPanel workspaceId="ws-1" client={client} />);

    expect((await screen.findAllByText("Kiểm tra đơn #123")).length).toBeGreaterThan(0);
    expect(client.listTraces).toHaveBeenCalledWith("ws-1", {
      q: undefined,
      conversationId: undefined,
      useCase: undefined,
      limit: 300,
    });

    // Truncation notice appears when total > runs.length and limit < 1000
    expect(screen.getByText(/Đang hiển thị 1 \/ 450 lượt gần nhất/i)).toBeInTheDocument();

    // Use case dropdown shows Vietnamese labels without raw UC-xx text
    const useCaseSelect = screen.getByLabelText("Lọc theo chức năng");
    expect(useCaseSelect).not.toHaveTextContent("UC-03");
    expect(useCaseSelect).toHaveTextContent("Tra cứu đơn hàng / lịch hẹn");

    fireEvent.change(useCaseSelect, { target: { value: "UC-03" } });
    await waitFor(() => {
      expect(client.listTraces).toHaveBeenLastCalledWith("ws-1", {
        q: undefined,
        conversationId: undefined,
        useCase: "UC-03",
        limit: 300,
      });
    });

    // Raising limit to 1000 via the truncation notice button updates limit and hides the notice
    fireEvent.click(screen.getByRole("button", { name: "Tải tối đa 1.000 lượt" }));
    await waitFor(() => {
      expect(client.listTraces).toHaveBeenLastCalledWith("ws-1", {
        q: undefined,
        conversationId: undefined,
        useCase: "UC-03",
        limit: 1000,
      });
    });
    expect(screen.queryByText(/Tăng giới hạn tải để xem thêm lịch sử cũ hơn/i)).not.toBeInTheDocument();
  });

  it("resets use_case and limit cleanly when workspaceId changes", async () => {
    const client: TraceExplorerClient = {
      listTraces: vi.fn().mockResolvedValue({
        workspace_id: "ws-1",
        total: 0,
        runs: [],
      }),
      getTrace: vi.fn(),
    };

    const { rerender } = render(<TraceExplorerPanel workspaceId="ws-1" client={client} />);
    await screen.findByText("Chưa có hội thoại nào khớp.");

    const useCaseSelect = screen.getByLabelText("Lọc theo chức năng");
    const limitSelect = screen.getByLabelText("Giới hạn số lượt tải");

    fireEvent.change(useCaseSelect, { target: { value: "UC-08" } });
    fireEvent.change(limitSelect, { target: { value: "1000" } });

    await waitFor(() => {
      expect(client.listTraces).toHaveBeenLastCalledWith("ws-1", {
        q: undefined,
        conversationId: undefined,
        useCase: "UC-08",
        limit: 1000,
      });
    });

    rerender(<TraceExplorerPanel workspaceId="ws-2" client={client} />);

    await waitFor(() => {
      expect(client.listTraces).toHaveBeenLastCalledWith("ws-2", {
        q: undefined,
        conversationId: undefined,
        useCase: undefined,
        limit: 300,
      });
    });
    expect(useCaseSelect).toHaveValue("");
    expect(limitSelect).toHaveValue("300");
  });

  it("toggles JSONL export bar, serializes UTC bounds and limit, downloads file, and revokes object URL", async () => {
    let resolveExport!: (value: { blob: Blob; filename: string }) => void;
    const exportMock = vi.fn().mockImplementation(
      () =>
        new Promise<{ blob: Blob; filename: string }>((resolve) => {
          resolveExport = resolve;
        })
    );
    const client: TraceExplorerClient = {
      listTraces: mockClient.listTraces,
      getTrace: vi.fn(),
      exportTraces: exportMock,
    };

    const createObjectURLSpy = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:trace-export-1");
    const revokeObjectURLSpy = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    const anchorClickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    try {
      render(<TraceExplorerPanel workspaceId="ws-1" client={client} />);
      await screen.findByText("Cho hỏi giờ mở cửa?");

      const toggleBtn = screen.getByRole("button", { name: /Xuất JSONL/i });
      expect(toggleBtn).toHaveAttribute("aria-expanded", "false");
      fireEvent.click(toggleBtn);
      expect(toggleBtn).toHaveAttribute("aria-expanded", "true");

      const sinceInput = screen.getByLabelText("Từ ngày");
      const untilInput = screen.getByLabelText("Đến ngày");
      const limitSelect = screen.getByLabelText("Số lượt tối đa");
      const downloadBtn = screen.getByRole("button", { name: /Tải xuống JSONL/i });

      expect(limitSelect).toHaveValue("0");
      expect(limitSelect).toHaveTextContent("Tất cả");
      expect(limitSelect).toHaveTextContent("1.000");
      expect(limitSelect).toHaveTextContent("5.000");
      expect(limitSelect).toHaveTextContent("10.000");
      expect(limitSelect).toHaveTextContent("50.000");

      fireEvent.change(sinceInput, { target: { value: "2026-01-10" } });
      fireEvent.change(untilInput, { target: { value: "2026-01-12" } });
      fireEvent.change(limitSelect, { target: { value: "5000" } });
      fireEvent.click(downloadBtn);

      expect(screen.getByRole("button", { name: /Đang xuất\.\.\./i })).toBeDisabled();

      const expectedSince = new Date(2026, 0, 10, 0, 0, 0, 0).toISOString();
      const expectedUntil = new Date(2026, 0, 12, 23, 59, 59, 999).toISOString();
      expect(exportMock).toHaveBeenCalledWith("ws-1", {
        since: expectedSince,
        until: expectedUntil,
        limit: 5000,
      });

      const blob = new Blob(['{"run_id":"run-1"}\n'], { type: "application/x-ndjson" });
      resolveExport({ blob, filename: "ws-1-traces.jsonl" });

      await waitFor(() => {
        expect(screen.getByRole("status")).toHaveTextContent("Đã tải xuống ws-1-traces.jsonl.");
      });
      expect(createObjectURLSpy).toHaveBeenCalledWith(blob);
      expect(anchorClickSpy).toHaveBeenCalledTimes(1);
      expect(revokeObjectURLSpy).toHaveBeenCalledWith("blob:trace-export-1");
      expect(screen.getByRole("button", { name: /Tải xuống JSONL/i })).not.toBeDisabled();
    } finally {
      createObjectURLSpy.mockRestore();
      revokeObjectURLSpy.mockRestore();
      anchorClickSpy.mockRestore();
    }
  });

  it("syncs export date fields from Lọc theo ngày and resets export state on workspace switch", async () => {
    const client: TraceExplorerClient = {
      listTraces: mockClient.listTraces,
      getTrace: vi.fn(),
      exportTraces: vi.fn(),
    };

    const { rerender } = render(<TraceExplorerPanel workspaceId="ws-1" client={client} />);
    await screen.findByText("Cho hỏi giờ mở cửa?");

    const daySelect = screen.getByLabelText("Lọc theo ngày") as HTMLSelectElement;
    const firstDayOption = daySelect.options[1]?.value;
    expect(firstDayOption).toBeTruthy();

    fireEvent.change(daySelect, { target: { value: firstDayOption } });
    fireEvent.click(screen.getByRole("button", { name: /Xuất JSONL/i }));

    const runDate = new Date("2026-01-12T10:00:00Z");
    const expectedYmd = `${String(runDate.getFullYear()).padStart(4, "0")}-${String(
      runDate.getMonth() + 1
    ).padStart(2, "0")}-${String(runDate.getDate()).padStart(2, "0")}`;

    const sinceInput = screen.getByLabelText("Từ ngày");
    const untilInput = screen.getByLabelText("Đến ngày");
    expect(sinceInput).toHaveValue(expectedYmd);
    expect(untilInput).toHaveValue(expectedYmd);

    // Owner can still edit dates independently
    fireEvent.change(sinceInput, { target: { value: "2026-01-15" } });
    fireEvent.change(untilInput, { target: { value: "2026-01-10" } });
    fireEvent.click(screen.getByRole("button", { name: /Tải xuống JSONL/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/Từ ngày không được sau đến ngày/i);

    // Switching workspace closes export bar and clears inputs and errors
    rerender(<TraceExplorerPanel workspaceId="ws-2" client={client} />);
    await waitFor(() => {
      expect(client.listTraces).toHaveBeenLastCalledWith("ws-2", {
        q: undefined,
        conversationId: undefined,
        useCase: undefined,
        limit: 300,
      });
    });
    expect(screen.queryByLabelText("Từ ngày")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Xuất JSONL/i }));
    expect(screen.getByLabelText("Từ ngày")).toHaveValue("");
    expect(screen.getByLabelText("Đến ngày")).toHaveValue("");
    expect(screen.getByLabelText("Số lượt tối đa")).toHaveValue("0");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("blocks invalid date range and renders inline error notice without calling exportTraces", async () => {
    const exportMock = vi.fn();
    const client: TraceExplorerClient = {
      listTraces: mockClient.listTraces,
      getTrace: vi.fn(),
      exportTraces: exportMock,
    };

    render(<TraceExplorerPanel workspaceId="ws-1" client={client} />);
    await screen.findByText("Cho hỏi giờ mở cửa?");

    fireEvent.click(screen.getByRole("button", { name: /Xuất JSONL/i }));
    fireEvent.change(screen.getByLabelText("Từ ngày"), { target: { value: "2026-02-10" } });
    fireEvent.change(screen.getByLabelText("Đến ngày"), { target: { value: "2026-02-01" } });
    fireEvent.click(screen.getByRole("button", { name: /Tải xuống JSONL/i }));

    expect(exportMock).not.toHaveBeenCalled();
    expect(await screen.findByRole("alert")).toHaveTextContent(/Từ ngày không được sau đến ngày/i);
  });

  it("renders inline info notice on empty export and error notice on API failure without clearing table", async () => {
    const exportMock = vi
      .fn()
      .mockResolvedValueOnce({
        blob: new Blob([], { type: "application/x-ndjson" }),
        filename: "ws-1-traces.jsonl",
      })
      .mockRejectedValueOnce(new Error("Xuất file trace thất bại (429)"));

    const client: TraceExplorerClient = {
      listTraces: mockClient.listTraces,
      getTrace: vi.fn(),
      exportTraces: exportMock,
    };

    const createObjectURLSpy = vi.spyOn(URL, "createObjectURL");
    try {
      render(<TraceExplorerPanel workspaceId="ws-1" client={client} />);
      await screen.findByText("Cho hỏi giờ mở cửa?");

      fireEvent.click(screen.getByRole("button", { name: /Xuất JSONL/i }));
      fireEvent.click(screen.getByRole("button", { name: /Tải xuống JSONL/i }));

      expect(await screen.findByRole("status")).toHaveTextContent(/Không có lượt trace nào/i);
      expect(createObjectURLSpy).not.toHaveBeenCalled();

      // Trigger API failure and confirm table stays intact
      fireEvent.click(screen.getByRole("button", { name: /Tải xuống JSONL/i }));
      expect(await screen.findByRole("alert")).toHaveTextContent("Xuất file trace thất bại (429)");
      expect(screen.getByText("Cho hỏi giờ mở cửa?")).toBeInTheDocument();
    } finally {
      createObjectURLSpy.mockRestore();
    }
  });

  it("renders healthy readiness pill and expands details when client.getReadiness resolves ok", async () => {
    const clientWithReadiness: TraceExplorerClient = {
      ...mockClient,
      getReadiness: vi.fn().mockResolvedValue({
        status: "ok",
        version: "2.0.1",
        timestamp: "2026-12-25T09:00:00Z",
        telemetry: {
          enabled: true,
          auth_verified: true,
          error_count: 0,
          last_error: null,
        },
      }),
    };

    render(<TraceExplorerPanel workspaceId="ws-1" client={clientWithReadiness} />);

    const badgeButton = await screen.findByRole("button", {
      name: /Trạng thái hệ thống: Sẵn sàng/i,
    });
    fireEvent.click(badgeButton);

    expect(screen.getByText("2.0.1")).toBeInTheDocument();
    expect(screen.getByText("Đang bật")).toBeInTheDocument();
    expect(screen.getByText("Đã xác thực")).toBeInTheDocument();
  });

  it("renders degraded warning banner with error_count and last_error in TraceExplorerPanel", async () => {
    const clientWithDegraded: TraceExplorerClient = {
      ...mockClient,
      getReadiness: vi.fn().mockResolvedValue({
        status: "degraded",
        version: "2.0.1",
        timestamp: "2026-12-25T09:10:00Z",
        telemetry: {
          enabled: true,
          auth_verified: false,
          error_count: 5,
          last_error: "auth_check: ConnectionError",
        },
      }),
    };

    render(<TraceExplorerPanel workspaceId="ws-1" client={clientWithDegraded} />);

    await screen.findByText(/Hệ thống đang ở trạng thái suy giảm/i);
    expect(screen.getByText("auth_check: ConnectionError")).toBeInTheDocument();
    expect(screen.getByText("5")).toBeInTheDocument();
    expect(await screen.findByText("Cho hỏi giờ mở cửa?")).toBeInTheDocument();
  });

  it("renders unavailable pill on readiness probe failure without blocking trace loading", async () => {
    const clientWithFailedReadiness: TraceExplorerClient = {
      ...mockClient,
      getReadiness: vi.fn().mockRejectedValue(new Error("Probe failed")),
    };

    render(<TraceExplorerPanel workspaceId="ws-1" client={clientWithFailedReadiness} />);

    await screen.findByRole("button", {
      name: /Trạng thái hệ thống: Không kiểm tra được/i,
    });
    expect(await screen.findByText("Cho hỏi giờ mở cửa?")).toBeInTheDocument();
  });

  it("omits readiness badge cleanly when optional client.getReadiness is not provided", async () => {
    render(<TraceExplorerPanel workspaceId="ws-1" client={mockClient} />);

    await screen.findByText("Cho hỏi giờ mở cửa?");
    expect(screen.queryByRole("button", { name: /Trạng thái hệ thống:/i })).not.toBeInTheDocument();
  });

  it("renders worker warning pill and worker diagnostics in TraceExplorerPanel when queue has dead-lettered jobs", async () => {
    const clientWithWorkerWarning: TraceExplorerClient = {
      ...mockClient,
      getReadiness: vi.fn().mockResolvedValue({
        status: "ok",
        version: "2.0.1",
        timestamp: "2026-12-25T09:15:00Z",
        telemetry: {
          enabled: true,
          auth_verified: true,
          error_count: 0,
          last_error: null,
        },
        sse_delivery_worker: {
          enqueued: 50,
          flushed: 50,
          dropped: 0,
          batches_flushed: 5,
          errors: 0,
          pending: 0,
          running: true,
        },
        messenger_queue: {
          mode: "valkey",
          running: true,
          enqueued: 20,
          succeeded: 18,
          retried: 1,
          dead_lettered: 2,
          dropped: 0,
          pending: 0,
        },
      }),
    };

    render(<TraceExplorerPanel workspaceId="ws-1" client={clientWithWorkerWarning} />);

    const badgeButton = await screen.findByRole("button", {
      name: /Trạng thái hệ thống: Cảnh báo worker/i,
    });
    expect(await screen.findByText("Cảnh báo worker nền")).toBeInTheDocument();
    expect(screen.getByText("Hàng đợi Messenger: 2 dead-letter")).toBeInTheDocument();

    fireEvent.click(badgeButton);
    expect(screen.getByText("SSE delivery worker")).toBeInTheDocument();
    expect(screen.getByText("Hàng đợi Messenger")).toBeInTheDocument();
  });

  it("loads the matching trace run automatically when initialRunId is provided", async () => {
    const getTrace = vi.fn().mockResolvedValue({
      summary: {
        run_id: "run-2",
        conversation_id: "conv-2",
        channel: "messenger",
        timestamp: "2026-01-12T11:00:00Z",
        handler: "uc02",
        use_cases: [],
        intent: "faq",
        status: "success",
        latency_ms: 510,
        total_tokens: 210,
        estimated_cost_usd: 0.0015,
        tool_calls_count: 0,
        uc08_verdict: null,
        staff_review: null,
        input_preview: "Có giao hàng hỏa tốc không?",
        reply_preview: "Có giao hỏa tốc trong 2 giờ.",
      },
      workspace_id: "ws-1",
      nodes: [],
      classification: null,
      retrieval: null,
      tool_calls: [],
      skills: [],
      reviewer: null,
      review: { uc08_verdict: null, staff_status: null, staff_reason: null, review_id: null },
      tokens: { total_tokens: 210, prompt_tokens: 120, completion_tokens: 90, estimated_cost_usd: 0.0015, sources: [] },
      memory: null,
      compaction: null,
      ticket_branch: [],
      money_guard: null,
      confirmations: [],
      errors: [],
      input_message: "Có giao hàng hỏa tốc không?",
      final_response: "Có giao hỏa tốc trong 2 giờ.",
      raw: [],
    });
    const deepLinkClient: TraceExplorerClient = {
      listTraces: mockClient.listTraces,
      getTrace,
    };

    render(<TraceExplorerPanel workspaceId="ws-1" client={deepLinkClient} initialRunId="run-2" />);

    await waitFor(() => {
      expect(getTrace).toHaveBeenCalledWith("ws-1", "run-2");
    });
    expect(await screen.findByText("Chi tiết lượt trả lời")).toBeInTheDocument();
    expect(await screen.findByText("Có giao hỏa tốc trong 2 giờ.")).toBeInTheDocument();
  });
});
