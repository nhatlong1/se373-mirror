import React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import PortalPage from "./page";
import { authService } from "@/services/authService";
import { portalKbService, SubscribeEventsOptions } from "@/services/portalKbService";
import { OperationEvent } from "@/types/portal";

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    replace: vi.fn(),
    push: vi.fn(),
  }),
}));

vi.mock("@/services/authService", () => ({
  authService: {
    getCurrentUser: vi.fn(),
    getToken: vi.fn(),
    getActiveWorkspaceId: vi.fn(),
    setActiveWorkspaceId: vi.fn(),
    getWorkspaces: vi.fn(),
    clearSession: vi.fn(),
    logout: vi.fn(),
  },
}));

vi.mock("@/services/portalKbService", () => ({
  portalKbService: {
    listDocuments: vi.fn(),
    getDocument: vi.fn(),
    subscribeWorkspaceEvents: vi.fn(),
    getOperation: vi.fn(),
    waitForOperation: vi.fn(),
    reindexDocument: vi.fn(),
    retractDocument: vi.fn(),
    deleteDocument: vi.fn(),
    rollbackDocument: vi.fn(),
    cancelOperation: vi.fn(),
    reconcile: vi.fn(),
  },
}));

describe("PortalPage SSE lifecycle, fallback gating, and concurrent op banner", () => {
  let capturedOnEvent: ((ev: OperationEvent) => void) | null = null;
  let capturedOptions: SubscribeEventsOptions | null = null;

  beforeEach(() => {
    vi.clearAllMocks();
    capturedOnEvent = null;
    capturedOptions = null;

    vi.mocked(authService.getCurrentUser).mockReturnValue({
      user_id: "u-owner",
      username: "owner_demo",
      email: "owner@example.com",
      full_name: "Owner Demo",
      role: "owner",
      created_at: "2026-01-01T00:00:00Z",
    });
    vi.mocked(authService.getToken).mockReturnValue("token-123");
    vi.mocked(authService.getActiveWorkspaceId).mockReturnValue("ws-1");
    vi.mocked(authService.getWorkspaces).mockResolvedValue([
      {
        workspace_id: "ws-1",
        name: "Workspace 1",
        owner_id: "u-owner",
        created_at: "2026-01-01T00:00:00Z",
      },
    ]);

    vi.mocked(portalKbService.listDocuments).mockResolvedValue({
      workspace_id: "ws-1",
      updated_at: "2026-01-01T00:00:00Z",
      documents: [
        {
          doc_id: "faq.md",
          doc_key: "key-faq",
          state: "STORED",
          active_version: 0,
          latest_version: 1,
          updated_at: "2026-01-01T00:00:00Z",
        },
        {
          doc_id: "policy.md",
          doc_key: "key-policy",
          state: "STORED",
          active_version: 0,
          latest_version: 1,
          updated_at: "2026-01-01T00:00:00Z",
        },
      ],
    });
    vi.mocked(portalKbService.getDocument).mockResolvedValue({
      workspace_id: "ws-1",
      doc_id: "faq.md",
      doc_key: "key-faq",
      doc_type: "markdown",
      state: "STORED",
      latest_version: 1,
      latest_sha256: "abc",
      active_version: 0,
      active_sha256: "",
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    });

    vi.mocked(portalKbService.subscribeWorkspaceEvents).mockImplementation(
      (_wsId, onEvent, options) => {
        capturedOnEvent = onEvent;
        capturedOptions = options ?? {};
        // Keep the stream open until aborted
        return new Promise<void>(() => {});
      }
    );
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("passes onOpen/onError to subscribeWorkspaceEvents and summarizes concurrent operations + optimistic doc updates", async () => {
    render(<PortalPage />);

    await waitFor(() => {
      expect(portalKbService.subscribeWorkspaceEvents).toHaveBeenCalledTimes(1);
    });
    expect(typeof capturedOptions?.onOpen).toBe("function");
    expect(typeof capturedOptions?.onError).toBe("function");

    // Mark SSE stream healthy
    act(() => {
      capturedOptions?.onOpen?.();
    });

    // Deliver two concurrent active operations over SSE
    act(() => {
      capturedOnEvent?.({
        op_id: "op_11111111",
        kind: "ingest",
        workspace_id: "ws-1",
        doc_id: "faq.md",
        seq: 1,
        at: "2026-01-01T00:00:05Z",
        status: "RUNNING",
        stage: "EMBEDDED",
        stage_index: 2,
        stage_count: 5,
        progress: [5, 20],
      });
      capturedOnEvent?.({
        op_id: "op_22222222",
        kind: "ingest",
        workspace_id: "ws-1",
        doc_id: "policy.md",
        seq: 1,
        at: "2026-01-01T00:00:06Z",
        status: "RUNNING",
        stage: "PARSED",
        stage_index: 1,
        stage_count: 5,
        progress: null,
      });
    });

    await waitFor(() => {
      expect(
        screen.getByText(
          /Đang xử lý 2 tác vụ \(2 đang chạy\) · gần nhất: 'policy\.md'/
        )
      ).toBeInTheDocument();
    });

    // Optimistic doc_state + version update when op_11111111 activates faq.md v2
    act(() => {
      capturedOnEvent?.({
        op_id: "op_11111111",
        kind: "ingest",
        workspace_id: "ws-1",
        doc_id: "faq.md",
        seq: 2,
        at: "2026-01-01T00:00:10Z",
        status: "SUCCEEDED",
        stage: "ACTIVE",
        stage_index: 4,
        stage_count: 5,
        doc_state: "ACTIVE",
        version: 2,
      });
    });

    await waitFor(() => {
      expect(screen.getByText("Đã index (v2)")).toBeInTheDocument();
    });
    expect(screen.getByText(/còn 1 tác vụ đang xử lý/)).toBeInTheDocument();
  });

  it("gates 2-second fallback polling on SSE health (onOpen pauses polling, onError enables it)", async () => {
    vi.mocked(portalKbService.getOperation).mockResolvedValue({
      op_id: "op_poll1234",
      kind: "index",
      workspace_id: "ws-1",
      doc_id: "faq.md",
      seq: 1,
      at: "2026-01-01T00:00:05Z",
      status: "RUNNING",
      stage: "PARSED",
      stage_index: 1,
      stage_count: 5,
    });
    vi.mocked(portalKbService.reindexDocument).mockResolvedValue({
      op_id: "op_poll1234",
      kind: "index",
      workspace_id: "ws-1",
      doc_id: "faq.md",
      status: "QUEUED",
      submitted_at: "2026-01-01T00:00:01Z",
    });

    render(<PortalPage />);

    await waitFor(() => {
      expect(portalKbService.subscribeWorkspaceEvents).toHaveBeenCalledTimes(1);
    });

    // Mark SSE healthy first
    act(() => {
      capturedOptions?.onOpen?.();
    });

    vi.useFakeTimers();

    // Trigger reindex via SSE-tracked action button in row menu
    // Open row action menu for faq.md
    const actionButtons = screen.getAllByRole("button", { name: /^Thao tác cho / });
    act(() => {
      actionButtons[0].click();
    });
    const reindexItem = screen.getByRole("menuitem", { name: "Index lại" });
    await act(async () => {
      reindexItem.click();
      await Promise.resolve();
    });

    // Advance 5 seconds while SSE is healthy: getOperation should NOT be called
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(portalKbService.getOperation).not.toHaveBeenCalled();

    // Simulate SSE error -> fallback polling should start running every 2 seconds
    act(() => {
      capturedOptions?.onError?.(new Error("stream dropped"));
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    expect(portalKbService.getOperation).toHaveBeenCalledWith("ws-1", "op_poll1234");
  });

  it("keeps FAILED SSE alerts visible and persistent even after subsequent RUNNING and SUCCEEDED events arrive", async () => {
    render(<PortalPage />);

    await waitFor(() => {
      expect(portalKbService.subscribeWorkspaceEvents).toHaveBeenCalledTimes(1);
    });

    act(() => {
      capturedOptions?.onOpen?.();
    });

    // Two concurrent batch upload operations start running
    act(() => {
      capturedOnEvent?.({
        op_id: "op_fail_1",
        kind: "ingest",
        workspace_id: "ws-1",
        doc_id: "broken.pdf",
        seq: 1,
        at: "2026-01-01T00:00:01Z",
        status: "RUNNING",
        stage: "PARSED",
        stage_index: 1,
        stage_count: 5,
      });
      capturedOnEvent?.({
        op_id: "op_ok_2",
        kind: "ingest",
        workspace_id: "ws-1",
        doc_id: "policy.md",
        seq: 1,
        at: "2026-01-01T00:00:02Z",
        status: "RUNNING",
        stage: "PARSED",
        stage_index: 1,
        stage_count: 5,
      });
    });

    // First operation FAILS
    act(() => {
      capturedOnEvent?.({
        op_id: "op_fail_1",
        kind: "ingest",
        workspace_id: "ws-1",
        doc_id: "broken.pdf",
        seq: 2,
        at: "2026-01-01T00:00:03Z",
        status: "FAILED",
        stage: "PARSED",
        stage_index: 1,
        stage_count: 5,
        failed_stage: "PARSED",
        error: { code: "PARSE_FAILED", message: "PDF bị hỏng" },
      });
    });

    const failedAlert = await screen.findByRole("alert");
    expect(failedAlert).toHaveTextContent(/broken\.pdf/);
    expect(failedAlert).toHaveTextContent(/PDF bị hỏng/);

    // Subsequent RUNNING and SUCCEEDED events arrive for op_ok_2
    act(() => {
      capturedOnEvent?.({
        op_id: "op_ok_2",
        kind: "ingest",
        workspace_id: "ws-1",
        doc_id: "policy.md",
        seq: 2,
        at: "2026-01-01T00:00:04Z",
        status: "RUNNING",
        stage: "EMBEDDED",
        stage_index: 2,
        stage_count: 5,
      });
      capturedOnEvent?.({
        op_id: "op_ok_2",
        kind: "ingest",
        workspace_id: "ws-1",
        doc_id: "policy.md",
        seq: 3,
        at: "2026-01-01T00:00:05Z",
        status: "SUCCEEDED",
        stage: "ACTIVE",
        stage_index: 4,
        stage_count: 5,
        doc_state: "ACTIVE",
        version: 1,
      });
    });

    // Both the FAILED alert and the SUCCEEDED toast are visible; FAILED was NOT overwritten
    expect(screen.getByRole("alert")).toHaveTextContent(/broken\.pdf/);
    expect(screen.getByText(/Hoàn tất.*'policy\.md'/)).toBeInTheDocument();

    // User explicitly dismisses the FAILED alert
    const dismissButtons = screen.getAllByRole("button", { name: "Đóng thông báo" });
    fireEvent.click(dismissButtons[0]);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
