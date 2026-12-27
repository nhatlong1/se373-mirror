import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import PortalPage from "./page";
import { authService } from "@/services/authService";
import { portalConfigService } from "@/services/portalConfigService";
import { portalKbService, SubscribeEventsOptions } from "@/services/portalKbService";
import { OperationEvent } from "@/types/portal";
import * as visibilityPoll from "@/utils/visibilityPoll";

const mockReplace = vi.fn();
const mockRouter = {
  replace: mockReplace,
  push: vi.fn(),
};

vi.mock("next/navigation", () => ({
  useRouter: () => mockRouter,
}));

vi.mock("@/services/authService", () => ({
  authService: {
    getCurrentUser: vi.fn(),
    getToken: vi.fn(),
    getActiveWorkspaceId: vi.fn(),
    setActiveWorkspaceId: vi.fn(),
    getMe: vi.fn(),
    getWorkspaces: vi.fn(),
    clearSession: vi.fn(),
    logout: vi.fn(),
  },
}));

vi.mock("@/services/portalKbService", () => ({
  MAX_DOCUMENT_ERRORS_BATCH_SIZE: 50,
  MAX_OPERATIONS_STATUS_BATCH_SIZE: 50,
  portalKbService: {
    listDocuments: vi.fn(),
    getDocument: vi.fn(),
    getDocumentErrors: vi.fn(),
    uploadDocument: vi.fn(),
    readVersionContent: vi.fn(),
    editDocument: vi.fn(),
    subscribeWorkspaceEvents: vi.fn(),
    getOperation: vi.fn(),
    getOperationsBatch: vi.fn(),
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
    vi.mocked(authService.getMe).mockImplementation(async () => authService.getCurrentUser()!);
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
    vi.mocked(portalKbService.getDocumentErrors).mockResolvedValue({});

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
    vi.mocked(portalKbService.getOperationsBatch).mockResolvedValue({
      operations: {
        op_poll1234: {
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
        },
      },
      missing_op_ids: [],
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

    // Advance 5 seconds while SSE is healthy: getOperationsBatch should NOT be called
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(portalKbService.getOperationsBatch).not.toHaveBeenCalled();

    // Simulate SSE error -> fallback batch polling should start running every 2 seconds
    act(() => {
      capturedOptions?.onError?.(new Error("stream dropped"));
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    expect(portalKbService.getOperationsBatch).toHaveBeenCalledWith("ws-1", ["op_poll1234"]);
  });

  it("pauses portal fallback polling when tab is hidden and prevents overlapping in-flight getOperationsBatch requests", async () => {
    let resolveBatch: ((res: { operations: Record<string, OperationEvent>; missing_op_ids: string[] }) => void) | null = null;
    vi.mocked(portalKbService.getOperationsBatch).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveBatch = resolve;
        })
    );
    vi.mocked(portalKbService.reindexDocument).mockResolvedValue({
      op_id: "op_slow1234",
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

    vi.useFakeTimers();

    // Start tracking an operation while SSE is disconnected
    const actionButtons = screen.getAllByRole("button", { name: /^Thao tác cho / });
    act(() => {
      actionButtons[0].click();
    });
    const reindexItem = screen.getByRole("menuitem", { name: "Index lại" });
    await act(async () => {
      reindexItem.click();
      await Promise.resolve();
    });

    // Hide tab -> 2s interval ticks must NOT poll
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "hidden",
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
    });
    expect(portalKbService.getOperationsBatch).not.toHaveBeenCalled();

    // Show tab -> immediate poll starts, and stays non-overlapping while slow request is in flight
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "visible",
    });
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await Promise.resolve();
    });
    expect(portalKbService.getOperationsBatch).toHaveBeenCalledTimes(1);

    // Advance 6s while first request is still pending -> no overlapping requests
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
    });
    expect(portalKbService.getOperationsBatch).toHaveBeenCalledTimes(1);

    // Resolve first request -> next 2s tick polls again
    await act(async () => {
      resolveBatch?.({
        operations: {
          op_slow1234: {
            op_id: "op_slow1234",
            kind: "index",
            workspace_id: "ws-1",
            doc_id: "faq.md",
            seq: 1,
            at: "2026-01-01T00:00:05Z",
            status: "RUNNING",
            stage: "PARSED",
            stage_index: 1,
            stage_count: 5,
          },
        },
        missing_op_ids: [],
      });
      await Promise.resolve();
      await Promise.resolve();
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    expect(portalKbService.getOperationsBatch).toHaveBeenCalledTimes(2);
  });

  it("issues 0 KB document fetches and 0 SSE connections when opening a non-KB tab with no tracked ops", async () => {
    window.history.replaceState(null, "", "/portal?tab=dashboard");
    vi.spyOn(portalConfigService, "getDashboard").mockResolvedValue({
      workspace_id: "ws-1",
      window_days: 7,
      total_runs: 0,
      kb_documents_active: 0,
      kb_documents_failed: 0,
      open_tickets: 0,
      pending_reviews: 0,
      handoff_rate: 0,
      avg_latency_ms: 0,
      daily_runs: [],
    } as never);

    try {
      render(<PortalPage />);

      await waitFor(() => {
        expect(screen.getByRole("tab", { name: "Thống kê" })).toHaveAttribute(
          "aria-selected",
          "true"
        );
      });

      expect(portalKbService.listDocuments).not.toHaveBeenCalled();
      expect(portalKbService.subscribeWorkspaceEvents).not.toHaveBeenCalled();
    } finally {
      window.history.replaceState(null, "", "/portal");
      vi.restoreAllMocks();
    }
  });

  it("links the Portal brand logo to /portal and shows the console switcher for owners", async () => {
    render(<PortalPage />);

    const brandLink = await screen.findByRole("link", { name: "BizCare" });
    expect(brandLink).toHaveAttribute("href", "/portal");

    const switcher = screen.getByRole("navigation", { name: "Chuyển đổi không gian làm việc" });
    const portalLink = switcher.querySelector('a[href="/portal"]');
    const staffLink = switcher.querySelector('a[href="/staff/inbox"]');
    expect(portalLink).toHaveAttribute("aria-current", "page");
    expect(staffLink).not.toBeNull();
  });

  it("hides the /staff/inbox link in isForbiddenRole for customer users and hides the console switcher", async () => {
    vi.mocked(authService.getCurrentUser).mockReturnValue({
      user_id: "u-cust",
      username: "customer_demo",
      email: "cust@example.com",
      full_name: "Customer Demo",
      role: "customer",
      created_at: "2026-01-01T00:00:00Z",
    });

    render(<PortalPage />);
    await screen.findByText("Bạn không có quyền truy cập trang này");
    expect(screen.queryByRole("link", { name: /Hộp thư/i })).not.toBeInTheDocument();
    expect(
      screen.queryByRole("navigation", { name: "Chuyển đổi không gian làm việc" })
    ).not.toBeInTheDocument();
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

  it("opens DocumentEditorModal from row menu, saves via editDocument, and tracks operation banner", async () => {
    vi.mocked(portalKbService.readVersionContent).mockResolvedValue("# Old FAQ");
    vi.mocked(portalKbService.editDocument).mockResolvedValue({
      op_id: "op_edit9999",
      kind: "ingest",
      workspace_id: "ws-1",
      doc_id: "faq.md",
      status: "QUEUED",
      submitted_at: "2026-01-01T00:01:00Z",
    });

    render(<PortalPage />);

    const trigger = await screen.findByRole("button", { name: "Thao tác cho faq.md" });
    fireEvent.click(trigger);

    const editMenuItem = screen.getByRole("menuitem", { name: "Chỉnh sửa nội dung" });
    fireEvent.click(editMenuItem);

    const textarea = await screen.findByDisplayValue("# Old FAQ");
    fireEvent.change(textarea, { target: { value: "# Updated FAQ" } });

    fireEvent.click(
      screen.getByRole("button", { name: /Lưu thay đổi & Kích hoạt Index lại/i })
    );

    await waitFor(() => {
      expect(portalKbService.editDocument).toHaveBeenCalledWith(
        "ws-1",
        "faq.md",
        "# Updated FAQ"
      );
    });
    expect(
      await screen.findByText(/Đã lưu chỉnh sửa cho 'faq\.md'/)
    ).toBeInTheDocument();
  });

  it("pauses SSE when hidden, resumes immediately on visible, and stops reconnecting on HTTP 401/403", async () => {
    vi.useFakeTimers();
    const { SseHttpError } = await import("@/utils/managedSse");
    const signals: AbortSignal[] = [];

    vi.mocked(portalKbService.subscribeWorkspaceEvents).mockImplementation(
      (_wsId, _onEvent, options) => {
        if (options?.signal) signals.push(options.signal);
        if (signals.length === 1) {
          options?.onOpen?.();
          return new Promise<void>(() => {});
        }
        options?.onError?.(new SseHttpError("Forbidden", 403));
        return Promise.resolve();
      }
    );

    render(<PortalPage />);
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(portalKbService.subscribeWorkspaceEvents).toHaveBeenCalledTimes(1);

    // Hide tab -> aborts active stream, issues 0 reconnects while hidden
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "hidden",
    });
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(signals[0]?.aborted).toBe(true);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30000);
    });
    expect(portalKbService.subscribeWorkspaceEvents).toHaveBeenCalledTimes(1);

    // Show tab -> reconnects immediately, receives terminal 403 -> stops reconnecting
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "visible",
    });
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(portalKbService.subscribeWorkspaceEvents).toHaveBeenCalledTimes(2);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(120000);
    });
    expect(portalKbService.subscribeWorkspaceEvents).toHaveBeenCalledTimes(2);
  });

  it("opens AuthModal directly on create_ws tab from header '+ Tạo doanh nghiệp mới' button and places DocumentListView before KnowledgeQueryPanel", async () => {
    render(<PortalPage />);

    const createWsBtn = await screen.findByRole("button", {
      name: /\+ Tạo doanh nghiệp mới/i,
    });

    // Document toolbar/search appears before the collapsed "Thử hỏi trợ lý" panel
    const searchInput = screen.getByLabelText("Tìm kiếm tài liệu theo tên");
    const queryToggle = screen.getByRole("button", { name: /Thử hỏi trợ lý/i });
    expect(queryToggle).toHaveAttribute("aria-expanded", "false");
    expect(
      searchInput.compareDocumentPosition(queryToggle) &
        Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();

    fireEvent.click(createWsBtn);

    expect(
      screen.getByRole("tab", { name: "+ Tạo Workspace" })
    ).toHaveAttribute("aria-selected", "true");
    expect(
      screen.getByLabelText(/Tên Doanh nghiệp \/ Cửa hàng \*/i)
    ).toBeInTheDocument();
  });

  it("makes zero getDocument calls on fetchDocuments and fetches errors only for documents flagged with has_error", async () => {
    vi.mocked(portalKbService.listDocuments).mockResolvedValueOnce({
      workspace_id: "ws-1",
      updated_at: "2026-01-01T00:00:00Z",
      documents: [
        {
          doc_id: "pending-1.md",
          doc_key: "key-p1",
          state: "STORED",
          active_version: 0,
          latest_version: 1,
          updated_at: "2026-01-01T00:00:00Z",
          has_error: false,
        },
        {
          doc_id: "failed-1.pdf",
          doc_key: "key-f1",
          state: "STORED",
          active_version: 0,
          latest_version: 1,
          updated_at: "2026-01-01T00:00:00Z",
          has_error: true,
        },
        {
          doc_id: "active-1.md",
          doc_key: "key-a1",
          state: "ACTIVE",
          active_version: 1,
          latest_version: 1,
          updated_at: "2026-01-01T00:00:00Z",
          has_error: false,
        },
      ],
    });
    vi.mocked(portalKbService.getDocumentErrors).mockResolvedValueOnce({
      "failed-1.pdf": {
        stage: "index",
        message: "Embedding quota exceeded",
        at: "2026-01-01T00:00:05Z",
      },
    });

    render(<PortalPage />);

    await screen.findByText("failed-1.pdf");
    await waitFor(() => {
      expect(portalKbService.getDocumentErrors).toHaveBeenCalledTimes(1);
    });
    expect(portalKbService.getDocumentErrors).toHaveBeenCalledWith("ws-1", ["failed-1.pdf"]);
    expect(portalKbService.getDocument).not.toHaveBeenCalled();
    expect(await screen.findByText("(Embedding quota exceeded)")).toBeInTheDocument();
  });

  it("skips getDocumentErrors completely when no STORED documents have has_error", async () => {
    render(<PortalPage />);

    await screen.findByText("faq.md");
    expect(portalKbService.listDocuments).toHaveBeenCalledTimes(1);
    expect(portalKbService.getDocument).not.toHaveBeenCalled();
    expect(portalKbService.getDocumentErrors).not.toHaveBeenCalled();
  });

  it("ingests 100 files over connected SSE with <= 4 concurrent uploads, 0 listDocuments refetches, and 0 getDocumentErrors calls", async () => {
    let inFlight = 0;
    let maxInFlight = 0;
    const totalFiles = 100;

    vi.mocked(portalKbService.uploadDocument).mockImplementation(
      async (_wsId, _file, relPath) => {
        inFlight += 1;
        maxInFlight = Math.max(maxInFlight, inFlight);
        // Yield a microtask so concurrent workers overlap
        await Promise.resolve();
        const docId = relPath ?? "file.md";
        const opId = `op_${docId}`;
        inFlight -= 1;
        return {
          op_id: opId,
          kind: "ingest",
          workspace_id: "ws-1",
          doc_id: docId,
          status: "QUEUED",
          submitted_at: "2026-01-01T00:00:01Z",
        };
      }
    );

    render(<PortalPage />);
    await screen.findByText("faq.md");
    expect(portalKbService.listDocuments).toHaveBeenCalledTimes(1);

    // Connect SSE stream
    act(() => {
      capturedOptions?.onOpen?.();
    });

    // Open DirectoryIngestModal
    fireEvent.click(screen.getByRole("button", { name: /Tải thư mục/i }));
    const dialog = await screen.findByRole("dialog");
    const fileInput = dialog.querySelector<HTMLInputElement>('input[type="file"]')!;

    const batchFiles = Array.from({ length: totalFiles }, (_, idx) => {
      const name = `batch-${String(idx).padStart(3, "0")}.md`;
      return new File([`body-${idx}`], name, { type: "text/markdown" });
    });
    fireEvent.change(fileInput, { target: { files: batchFiles } });

    fireEvent.click(
      within(dialog).getByRole("button", { name: new RegExp(`Tải lên ${totalFiles} tệp`, "i") })
    );

    await waitFor(() => {
      expect(portalKbService.uploadDocument).toHaveBeenCalledTimes(totalFiles);
    });
    expect(maxInFlight).toBeLessThanOrEqual(4);
    expect(maxInFlight).toBeGreaterThanOrEqual(2);

    // Emit STORED + terminal ACTIVE/FAILED SSE events with document_entry for all 100 files
    act(() => {
      for (let idx = 0; idx < totalFiles; idx += 1) {
        const docId = `batch-${String(idx).padStart(3, "0")}.md`;
        const opId = `op_${docId}`;
        const docKey = `key-${idx}`;
        const storedAt = "2026-01-01T00:00:05Z";
        const doneAt = "2026-01-01T00:00:10Z";

        capturedOnEvent?.({
          op_id: opId,
          kind: "ingest",
          workspace_id: "ws-1",
          doc_id: docId,
          seq: 1,
          at: storedAt,
          status: "RUNNING",
          stage: "STORED",
          stage_index: 3,
          stage_count: 5,
          doc_state: "STORED",
          version: 1,
          document_entry: {
            doc_id: docId,
            doc_key: docKey,
            state: "STORED",
            active_version: 1,
            latest_version: 1,
            updated_at: storedAt,
            source_url: null,
            show_quote: true,
            has_error: false,
          },
        });

        if (idx === 99) {
          capturedOnEvent?.({
            op_id: opId,
            kind: "ingest",
            workspace_id: "ws-1",
            doc_id: docId,
            seq: 2,
            at: doneAt,
            status: "FAILED",
            stage: "ACTIVE",
            stage_index: 4,
            stage_count: 5,
            failed_stage: "ACTIVE",
            error: { code: "INDEX_FAILED", message: "Vector timeout" },
            doc_state: "STORED",
            version: 1,
            document_entry: {
              doc_id: docId,
              doc_key: docKey,
              state: "STORED",
              active_version: 1,
              latest_version: 1,
              updated_at: doneAt,
              source_url: null,
              show_quote: true,
              has_error: true,
            },
          });
        } else {
          capturedOnEvent?.({
            op_id: opId,
            kind: "ingest",
            workspace_id: "ws-1",
            doc_id: docId,
            seq: 2,
            at: doneAt,
            status: "SUCCEEDED",
            stage: "ACTIVE",
            stage_index: 4,
            stage_count: 5,
            doc_state: "ACTIVE",
            version: 1,
            document_entry: {
              doc_id: docId,
              doc_key: docKey,
              state: "ACTIVE",
              active_version: 1,
              latest_version: 1,
              updated_at: doneAt,
              source_url: null,
              show_quote: true,
              has_error: false,
            },
          });
        }
      }
    });

    // Zero additional listDocuments refetches beyond initial mount, and zero getDocumentErrors calls
    expect(portalKbService.listDocuments).toHaveBeenCalledTimes(1);
    expect(portalKbService.getDocumentErrors).not.toHaveBeenCalled();

    // Verify new rows were inserted and patched in place (search for both succeeded and failed doc)
    const searchInput = screen.getByLabelText("Tìm kiếm tài liệu theo tên");
    fireEvent.change(searchInput, { target: { value: "batch-000.md" } });
    expect(await screen.findByText("batch-000.md")).toBeInTheDocument();

    fireEvent.change(searchInput, { target: { value: "batch-099.md" } });
    expect(await screen.findByText("batch-099.md")).toBeInTheDocument();
    expect(await screen.findByText("(Vector timeout)")).toBeInTheDocument();
    expect(portalKbService.getDocumentErrors).not.toHaveBeenCalled();
  });

  it("triggers one coalesced listDocuments refresh on SSE reconnect and aborts superseded requests", async () => {
    vi.useFakeTimers();
    const capturedSignals: AbortSignal[] = [];
    const listResolvers: Array<() => void> = [];

    vi.mocked(portalKbService.listDocuments).mockImplementation(
      (_wsId, options) => {
        if (options?.signal) {
          capturedSignals.push(options.signal);
        }
        return new Promise((resolve) => {
          listResolvers.push(() =>
            resolve({
              workspace_id: "ws-1",
              updated_at: "2026-01-01T00:00:00Z",
              documents: [
                {
                  doc_id: "faq.md",
                  doc_key: "key-faq",
                  state: "ACTIVE",
                  active_version: 1,
                  latest_version: 1,
                  updated_at: "2026-01-01T00:00:00Z",
                },
              ],
            })
          );
        });
      }
    );

    render(<PortalPage />);
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(portalKbService.listDocuments).toHaveBeenCalledTimes(1);

    // Resolve initial mount fetch
    await act(async () => {
      listResolvers.shift()?.();
      await Promise.resolve();
    });

    // Initial SSE open does not trigger an extra fetch
    act(() => {
      capturedOptions?.onOpen?.();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(500);
    });
    expect(portalKbService.listDocuments).toHaveBeenCalledTimes(1);

    // Drop SSE and reconnect -> triggers exactly one coalesced refresh after 300ms debounce
    act(() => {
      capturedOptions?.onError?.(new Error("network drop"));
      capturedOptions?.onOpen?.();
      capturedOptions?.onError?.(new Error("brief flap"));
      capturedOptions?.onOpen?.();
    });

    // Before 300ms debounce elapses, no fetch yet
    await act(async () => {
      await vi.advanceTimersByTimeAsync(200);
    });
    expect(portalKbService.listDocuments).toHaveBeenCalledTimes(1);

    // After 300ms debounce elapses, exactly 1 coalesced fetch starts
    await act(async () => {
      await vi.advanceTimersByTimeAsync(150);
    });
    expect(portalKbService.listDocuments).toHaveBeenCalledTimes(2);
    const firstReconnectSignal = capturedSignals[1];
    expect(firstReconnectSignal?.aborted).toBe(false);

    // While reconnect fetch is still in flight, another disconnect+reconnect supersedes and aborts it
    act(() => {
      capturedOptions?.onError?.(new Error("second drop"));
      capturedOptions?.onOpen?.();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(350);
    });
    expect(portalKbService.listDocuments).toHaveBeenCalledTimes(3);
    expect(firstReconnectSignal?.aborted).toBe(true);
    expect(capturedSignals[2]?.aborted).toBe(false);
  });
});

describe("PortalPage unsaved-changes guard and sticky save bar", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState(null, "", "/portal");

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
    vi.mocked(authService.getMe).mockImplementation(async () => authService.getCurrentUser()!);
    vi.mocked(authService.getWorkspaces).mockResolvedValue([
      {
        workspace_id: "ws-1",
        name: "Mộc Miên Florist",
        owner_id: "u-owner",
        created_at: "2026-01-01T00:00:00Z",
      },
      {
        workspace_id: "ws-2",
        name: "Iron Việt Fitness",
        owner_id: "u-owner",
        created_at: "2026-01-01T00:00:00Z",
      },
    ]);

    vi.mocked(portalKbService.listDocuments).mockResolvedValue({
      workspace_id: "ws-1",
      updated_at: "2026-01-01T00:00:00Z",
      documents: [],
    });
    vi.mocked(portalKbService.subscribeWorkspaceEvents).mockImplementation(
      () => new Promise<void>(() => {})
    );
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("guards tab switch when AssistantConfigPanel is dirty: stay, save-failure, save-and-switch, and discard", async () => {
    vi.spyOn(portalConfigService, "getAssistant").mockResolvedValue({
      assistant_name: "Mộc Miên AI",
      greeting: "Xin chào, em là trợ lý AI của tiệm hoa Mộc Miên.",
      greeting_has_ai_notice: true,
      brand_voice: "Luôn xưng em, lịch sự, ngắn gọn và rõ ràng.",
      widget_theme: "light",
      staff_hours: "08:00-21:00",
    });
    const saveAssistantSpy = vi
      .spyOn(portalConfigService, "saveAssistant")
      .mockRejectedValueOnce(new Error("Lỗi máy chủ tạm thời"))
      .mockResolvedValueOnce({
        assistant_name: "Mộc Miên AI",
        greeting: "Xin chào, em là trợ lý AI của tiệm hoa Mộc Miên.",
        greeting_has_ai_notice: true,
        brand_voice: "Giọng thương hiệu mới đã cập nhật rất rõ ràng.",
        widget_theme: "light",
        staff_hours: "08:00-21:00",
      });

    render(<PortalPage />);

    // Clean switch from KB -> Assistant requires no confirmation
    const assistantTab = await screen.findByRole("tab", { name: "Trợ lý" });
    fireEvent.click(assistantTab);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    const voiceInput = await screen.findByLabelText(/Giọng thương hiệu/);
    fireEvent.change(voiceInput, {
      target: { value: "Giọng thương hiệu mới đã cập nhật rất rõ ràng." },
    });

    // Sticky bar appears
    expect(screen.getByRole("region", { name: "Thao tác lưu cấu hình" })).toBeInTheDocument();

    // Clicking another tab opens confirmation dialog without unmounting AssistantConfigPanel
    fireEvent.click(screen.getByRole("tab", { name: "Tri thức" }));
    const dialog = screen.getByRole("dialog", { name: "Bạn có thay đổi chưa lưu" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(voiceInput).toBeInTheDocument();

    // Choosing "Ở lại" closes dialog and preserves unsaved value
    fireEvent.click(within(dialog).getByRole("button", { name: "Ở lại" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(voiceInput).toHaveValue("Giọng thương hiệu mới đã cập nhật rất rõ ràng.");

    // Choosing "Lưu & chuyển" when save fails cancels navigation and shows error notice
    fireEvent.click(screen.getByRole("tab", { name: "Tri thức" }));
    const dialog2 = screen.getByRole("dialog", { name: "Bạn có thay đổi chưa lưu" });
    fireEvent.click(within(dialog2).getByRole("button", { name: "Lưu & chuyển" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(screen.getByText("Lỗi máy chủ tạm thời")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Trợ lý" })).toHaveAttribute("aria-selected", "true");

    // Retrying "Lưu & chuyển" succeeds and completes tab switch
    fireEvent.click(screen.getByRole("tab", { name: "Tri thức" }));
    const dialog3 = screen.getByRole("dialog", { name: "Bạn có thay đổi chưa lưu" });
    fireEvent.click(within(dialog3).getByRole("button", { name: "Lưu & chuyển" }));

    await waitFor(() => {
      expect(saveAssistantSpy).toHaveBeenCalledTimes(2);
      expect(screen.getByRole("tab", { name: "Tri thức" })).toHaveAttribute("aria-selected", "true");
    });
  });

  it("guards workspace switch while editing BusinessApiCard and discards edits on confirm", async () => {
    vi.spyOn(portalConfigService, "getBusiness").mockResolvedValue({
      brand_name: "Tiệm hoa Mộc Miên",
      hotline: "0912345678",
      zalo: null,
      kb_relevance_threshold: 0.3,
      profile_retention_days: 30,
      review_triggers: ["complaint"],
      api_profile: {},
    });
    vi.spyOn(portalConfigService, "getBusinessApi").mockResolvedValue({
      connected: true,
      business_api_url: "https://api.example.com",
      token_saved: true,
      meta_synced: true,
      api_profile: {},
      capabilities: null,
    });

    render(<PortalPage />);

    const businessTab = await screen.findByRole("tab", { name: "Doanh nghiệp" });
    fireEvent.click(businessTab);

    const urlInput = await screen.findByLabelText(/Base URL của Business API/);
    fireEvent.change(urlInput, { target: { value: "https://api.new-domain.vn" } });

    const wsSelect = screen.getByLabelText("Chọn không gian làm việc");
    expect(wsSelect).toHaveValue("ws-1");

    // Attempt workspace switch -> selector stays on ws-1 and dialog opens
    fireEvent.change(wsSelect, { target: { value: "ws-2" } });
    expect(wsSelect).toHaveValue("ws-1");
    const dialog = screen.getByRole("dialog", { name: "Bạn có thay đổi chưa lưu" });

    // Choose "Bỏ thay đổi & chuyển" -> switches workspace to ws-2
    fireEvent.click(within(dialog).getByRole("button", { name: "Bỏ thay đổi & chuyển" }));
    await waitFor(() => {
      expect(wsSelect).toHaveValue("ws-2");
    });
    expect(authService.setActiveWorkspaceId).toHaveBeenCalledWith("ws-2");
  });
});

describe("PortalPage startup profile hydration via authService.getMe()", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState(null, "", "/portal");
    vi.mocked(authService.getToken).mockReturnValue("token-123");
    vi.mocked(authService.getActiveWorkspaceId).mockReturnValue("ws-1");
    vi.mocked(authService.getCurrentUser).mockReturnValue({
      user_id: "u-owner",
      username: "owner_demo",
      email: "owner@example.com",
      full_name: "Stale Cached Owner",
      role: "owner",
      created_at: "2026-01-01T00:00:00Z",
    });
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
      documents: [],
    });
    vi.mocked(portalKbService.subscribeWorkspaceEvents).mockImplementation(
      () => new Promise<void>(() => {})
    );
  });

  it("refreshes stale cached user profile with live getMe() response on mount", async () => {
    vi.mocked(authService.getMe).mockResolvedValueOnce({
      user_id: "u-owner",
      username: "owner_demo",
      email: "owner@example.com",
      full_name: "Live Hydrated Owner",
      role: "owner",
      created_at: "2026-01-01T00:00:00Z",
    });

    render(<PortalPage />);

    expect(
      await screen.findByRole("button", { name: /Live Hydrated Owner/i })
    ).toBeInTheDocument();
    expect(authService.getMe).toHaveBeenCalledTimes(1);
  });

  it("redirects to /staff/inbox when live getMe() returns a staff user", async () => {
    vi.mocked(authService.getMe).mockResolvedValueOnce({
      user_id: "u-staff",
      username: "staff_lan",
      email: "lan@example.com",
      full_name: "Lan Staff",
      role: "staff",
      created_at: "2026-01-01T00:00:00Z",
    });

    render(<PortalPage />);

    await waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith("/staff/inbox");
    });
  });

  it("clears stale session and opens login modal when getMe() rejects", async () => {
    vi.mocked(authService.getMe).mockRejectedValueOnce(new Error("Unauthorized"));

    render(<PortalPage />);

    await waitFor(() => {
      expect(authService.clearSession).toHaveBeenCalledTimes(1);
    });
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("ignores late getMe() rejection after unmount without clearing session", async () => {
    let rejectMe: ((err: Error) => void) | undefined;
    vi.mocked(authService.getMe).mockImplementationOnce(
      () =>
        new Promise((_resolve, reject) => {
          rejectMe = reject;
        })
    );

    const { unmount } = render(<PortalPage />);
    unmount();

    await act(async () => {
      rejectMe?.(new Error("Late rejection"));
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(authService.clearSession).not.toHaveBeenCalled();
  });
});

describe("PortalPage tab gating, SSE lifecycle across tabs, and bounded fallback polling", () => {
  let capturedOnEvent: ((ev: OperationEvent) => void) | null = null;
  let capturedOptions: SubscribeEventsOptions | null = null;
  let capturedSignals: AbortSignal[] = [];

  beforeEach(() => {
    vi.clearAllMocks();
    capturedOnEvent = null;
    capturedOptions = null;
    capturedSignals = [];
    window.history.replaceState(null, "", "/portal");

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
    vi.mocked(authService.getMe).mockImplementation(async () => authService.getCurrentUser()!);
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
          doc_id: "errored.pdf",
          doc_key: "key-err",
          state: "STORED",
          active_version: 0,
          latest_version: 1,
          updated_at: "2026-01-01T00:00:00Z",
          has_error: true,
        },
      ],
    });
    vi.mocked(portalKbService.getDocumentErrors).mockResolvedValue({
      "errored.pdf": {
        stage: "PARSED",
        message: "PDF parse failed",
        at: "2026-01-01T00:00:05Z",
      },
    });
    vi.mocked(portalKbService.subscribeWorkspaceEvents).mockImplementation(
      (_wsId, onEvent, options) => {
        capturedOnEvent = onEvent;
        capturedOptions = options ?? {};
        if (options?.signal) {
          capturedSignals.push(options.signal);
        }
        return new Promise<void>(() => {});
      }
    );

    vi.spyOn(portalConfigService, "getDashboard").mockImplementation(
      () => new Promise(() => {})
    );
    vi.spyOn(portalConfigService, "getReadiness").mockImplementation(
      () => new Promise(() => {})
    );
    vi.spyOn(portalConfigService, "getAssistant").mockResolvedValue({
      assistant_name: "Mộc Miên AI",
      greeting: "Xin chào, em là trợ lý AI.",
      greeting_has_ai_notice: true,
      brand_voice: "Lịch sự và rõ ràng.",
      widget_theme: "light",
      staff_hours: "08:00-21:00",
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    window.history.replaceState(null, "", "/portal");
  });

  it("makes 0 KB requests when opening /portal?tab=dashboard and loads once on switching to kb", async () => {
    window.history.replaceState(null, "", "/portal?tab=dashboard");

    render(<PortalPage />);

    const dashboardTab = await screen.findByRole("tab", { name: "Thống kê" });
    expect(dashboardTab).toHaveAttribute("aria-selected", "true");

    // Allow any pending microtasks to settle
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(portalKbService.listDocuments).toHaveBeenCalledTimes(0);
    expect(portalKbService.getDocumentErrors).toHaveBeenCalledTimes(0);
    expect(portalKbService.subscribeWorkspaceEvents).toHaveBeenCalledTimes(0);

    // Switching to kb loads documents once and opens subscribeWorkspaceEvents once
    fireEvent.click(screen.getByRole("tab", { name: "Tri thức" }));

    await waitFor(() => {
      expect(portalKbService.listDocuments).toHaveBeenCalledTimes(1);
      expect(portalKbService.getDocumentErrors).toHaveBeenCalledTimes(1);
      expect(portalKbService.subscribeWorkspaceEvents).toHaveBeenCalledTimes(1);
    });
  });

  it("keeps SSE open across tab switches while an operation is active, defers doc refreshes on non-KB tabs, and closes SSE on terminal event", async () => {
    vi.mocked(portalKbService.reindexDocument).mockResolvedValue({
      op_id: "op_tab_keep_1",
      kind: "index",
      workspace_id: "ws-1",
      doc_id: "errored.pdf",
      status: "QUEUED",
      submitted_at: "2026-01-01T00:00:01Z",
    });

    render(<PortalPage />);

    await waitFor(() => {
      expect(portalKbService.listDocuments).toHaveBeenCalledTimes(1);
      expect(portalKbService.subscribeWorkspaceEvents).toHaveBeenCalledTimes(1);
    });

    act(() => {
      capturedOptions?.onOpen?.();
    });

    // Start an operation on kb tab
    const rowTrigger = await screen.findByRole("button", { name: "Thao tác cho errored.pdf" });
    fireEvent.click(rowTrigger);
    fireEvent.click(screen.getByRole("menuitem", { name: "Index lại" }));

    await waitFor(() => {
      expect(portalKbService.reindexDocument).toHaveBeenCalledTimes(1);
    });

    // Switch to assistant tab while operation is in flight
    fireEvent.click(screen.getByRole("tab", { name: "Trợ lý" }));
    await waitFor(() => {
      expect(screen.getByRole("tab", { name: "Trợ lý" })).toHaveAttribute("aria-selected", "true");
    });

    // SSE stream stays open without reconnecting
    expect(capturedSignals[0]?.aborted).toBe(false);
    expect(portalKbService.subscribeWorkspaceEvents).toHaveBeenCalledTimes(1);

    // SSE reconnect while on non-KB tab defers document list refresh
    vi.useFakeTimers();
    act(() => {
      capturedOptions?.onError?.(new Error("transient drop"));
      capturedOptions?.onOpen?.();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1600);
    });
    expect(portalKbService.listDocuments).toHaveBeenCalledTimes(1);

    // Operation reaches terminal state -> SSE closes cleanly, doc list refresh stays deferred
    act(() => {
      capturedOnEvent?.({
        op_id: "op_tab_keep_1",
        kind: "index",
        workspace_id: "ws-1",
        doc_id: "errored.pdf",
        seq: 2,
        at: "2026-01-01T00:00:10Z",
        status: "SUCCEEDED",
        stage: "ACTIVE",
        stage_index: 4,
        stage_count: 5,
        doc_state: "ACTIVE",
        version: 1,
      });
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1600);
    });
    expect(capturedSignals[0]?.aborted).toBe(true);
    expect(portalKbService.listDocuments).toHaveBeenCalledTimes(1);

    // Switching back to kb refreshes documents and reopens SSE
    vi.useRealTimers();
    fireEvent.click(screen.getByRole("tab", { name: "Tri thức" }));
    await waitFor(() => {
      expect(portalKbService.listDocuments).toHaveBeenCalledTimes(2);
      expect(portalKbService.subscribeWorkspaceEvents).toHaveBeenCalledTimes(2);
    });
  });

  it("with SSE disconnected and 12 tracked ops, calls startVisibilityGuardedPoll once, polls via 1 getOperationsBatch call per tick, and evicts missing_op_ids", async () => {
    const startPollSpy = vi.spyOn(visibilityPoll, "startVisibilityGuardedPoll");

    vi.mocked(portalKbService.uploadDocument).mockImplementation(
      async (_wsId, _file, relPath) => {
        const docId = relPath ?? "file.md";
        return {
          op_id: `op_${docId}`,
          kind: "ingest",
          workspace_id: "ws-1",
          doc_id: docId,
          status: "QUEUED",
          submitted_at: "2026-01-01T00:00:01Z",
        };
      }
    );

    let tickCount = 0;
    vi.mocked(portalKbService.getOperationsBatch).mockImplementation(
      async (_wsId, opIds) => {
        tickCount += 1;
        const operations: Record<string, OperationEvent> = {};
        const missing_op_ids: string[] = [];
        for (const opId of opIds) {
          if (tickCount === 1 && opId === "op_doc-03.md") {
            missing_op_ids.push(opId);
          } else {
            operations[opId] = {
              op_id: opId,
              kind: "ingest",
              workspace_id: "ws-1",
              doc_id: opId.replace(/^op_/, ""),
              seq: tickCount,
              at: `2026-01-01T00:00:0${tickCount + 4}Z`,
              status: "RUNNING",
              stage: tickCount === 1 ? "PARSED" : "EMBEDDED",
              stage_index: tickCount,
              stage_count: 5,
            };
          }
        }
        return { operations, missing_op_ids };
      }
    );

    render(<PortalPage />);
    await screen.findByText("errored.pdf");

    vi.useFakeTimers();

    // Upload 12 files via DirectoryIngestModal while SSE is disconnected
    fireEvent.click(screen.getByRole("button", { name: /Tải thư mục/i }));
    const dialog = screen.getByRole("dialog");
    const fileInput = dialog.querySelector<HTMLInputElement>('input[type="file"]')!;
    const batchFiles = Array.from({ length: 12 }, (_, idx) => {
      const name = `doc-${String(idx).padStart(2, "0")}.md`;
      return new File([`content-${idx}`], name, { type: "text/markdown" });
    });
    fireEvent.change(fileInput, { target: { files: batchFiles } });

    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: /Tải lên 12 tệp/i }));
      for (let i = 0; i < 20; i += 1) {
        await Promise.resolve();
      }
    });

    expect(portalKbService.uploadDocument).toHaveBeenCalledTimes(12);
    // Fallback polling effect must start only once across all 12 enqueued operations
    expect(startPollSpy).toHaveBeenCalledTimes(1);

    // Trigger first 2-second fallback poll tick -> 1 batch request for all 12 ops
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2050);
    });

    expect(portalKbService.getOperationsBatch).toHaveBeenCalledTimes(1);
    expect(portalKbService.getOperation).not.toHaveBeenCalled();
    expect(vi.mocked(portalKbService.getOperationsBatch).mock.calls[0]?.[1]).toHaveLength(12);
    // Evicting op_doc-03.md must NOT restart startVisibilityGuardedPoll
    expect(startPollSpy).toHaveBeenCalledTimes(1);

    // Next 2-second poll tick only polls the remaining 11 operations (op_doc-03.md evicted)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2050);
    });

    expect(portalKbService.getOperationsBatch).toHaveBeenCalledTimes(2);
    const secondTickOpIds = vi.mocked(portalKbService.getOperationsBatch).mock.calls[1]?.[1] ?? [];
    expect(secondTickOpIds).toHaveLength(11);
    expect(secondTickOpIds).not.toContain("op_doc-03.md");
    expect(startPollSpy).toHaveBeenCalledTimes(1);
  });
});
