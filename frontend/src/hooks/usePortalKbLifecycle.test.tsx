import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { usePortalKbLifecycle } from "./usePortalKbLifecycle";
import { portalKbService, SubscribeEventsOptions } from "@/services/portalKbService";
import * as visibilityPollModule from "@/utils/visibilityPoll";
import { OperationEvent, OperationHandle } from "@/types/portal";

vi.mock("@/services/portalKbService", () => ({
  MAX_DOCUMENT_ERRORS_BATCH_SIZE: 50,
  MAX_OPERATIONS_STATUS_BATCH_SIZE: 50,
  portalKbService: {
    listDocuments: vi.fn(),
    getDocumentErrors: vi.fn(),
    subscribeWorkspaceEvents: vi.fn(),
    getOperation: vi.fn(),
    getOperationsBatch: vi.fn(),
    waitForOperation: vi.fn(),
  },
}));

function makeHandle(opId: string, docId: string): OperationHandle {
  return {
    op_id: opId,
    kind: "ingest",
    workspace_id: "ws-1",
    doc_id: docId,
    status: "QUEUED",
    submitted_at: "2026-01-01T00:00:01Z",
  };
}

function makeEvent(
  opId: string,
  docId: string,
  overrides: Partial<OperationEvent> = {}
): OperationEvent {
  return {
    op_id: opId,
    kind: "ingest",
    workspace_id: "ws-1",
    doc_id: docId,
    seq: 1,
    at: "2026-01-01T00:00:05Z",
    status: "RUNNING",
    stage: "PARSED",
    stage_index: 1,
    stage_count: 5,
    ...overrides,
  };
}

describe("usePortalKbLifecycle", () => {
  let capturedOnEvent: ((ev: OperationEvent) => void) | null = null;
  let capturedOptions: SubscribeEventsOptions | null = null;

  beforeEach(() => {
    vi.clearAllMocks();
    capturedOnEvent = null;
    capturedOptions = null;

    vi.mocked(portalKbService.listDocuments).mockResolvedValue({
      workspace_id: "ws-1",
      updated_at: "2026-01-01T00:00:00Z",
      documents: [],
    });
    vi.mocked(portalKbService.getDocumentErrors).mockResolvedValue({});
    vi.mocked(portalKbService.getOperationsBatch).mockResolvedValue({
      operations: {},
      missing_op_ids: [],
    });
    vi.mocked(portalKbService.subscribeWorkspaceEvents).mockImplementation(
      (_wsId, onEvent, options) => {
        capturedOnEvent = onEvent;
        capturedOptions = options ?? {};
        return new Promise<void>(() => {});
      }
    );
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("stays completely idle on non-KB tabs with no tracked operations (0 doc requests, 0 SSE connections)", async () => {
    const pushAlert = vi.fn();
    const clearAlertToasts = vi.fn();

    const { rerender } = renderHook(
      ({ isKbTabActive }: { isKbTabActive: boolean }) =>
        usePortalKbLifecycle({
          userId: "u-owner",
          userRole: "owner",
          workspaceId: "ws-1",
          isKbTabActive,
          pushAlert,
          clearAlertToasts,
        }),
      { initialProps: { isKbTabActive: false } }
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(portalKbService.listDocuments).not.toHaveBeenCalled();
    expect(portalKbService.subscribeWorkspaceEvents).not.toHaveBeenCalled();

    // Switching to KB tab initiates document fetch and SSE connection
    rerender({ isKbTabActive: true });

    await waitFor(() => {
      expect(portalKbService.listDocuments).toHaveBeenCalledTimes(1);
      expect(portalKbService.subscribeWorkspaceEvents).toHaveBeenCalledTimes(1);
    });
  });

  it("keeps SSE open when leaving KB tab with active operations, then closes it once all operations terminate", async () => {
    const pushAlert = vi.fn();
    const clearAlertToasts = vi.fn();

    const { result, rerender } = renderHook(
      ({ isKbTabActive }: { isKbTabActive: boolean }) =>
        usePortalKbLifecycle({
          userId: "u-owner",
          userRole: "owner",
          workspaceId: "ws-1",
          isKbTabActive,
          pushAlert,
          clearAlertToasts,
        }),
      { initialProps: { isKbTabActive: true } }
    );

    await waitFor(() => {
      expect(portalKbService.subscribeWorkspaceEvents).toHaveBeenCalledTimes(1);
    });
    const streamSignal = capturedOptions?.signal;
    expect(streamSignal?.aborted).toBe(false);

    act(() => {
      capturedOptions?.onOpen?.();
    });

    // Track an in-flight operation
    act(() => {
      result.current.trackNewOperation(
        makeHandle("op_active_1", "faq.md"),
        "Đang xử lý faq.md"
      );
    });
    expect(result.current.trackedOpIds).toEqual(["op_active_1"]);

    // Switch away from KB tab -> SSE stream must stay open (not aborted, not reconnected)
    rerender({ isKbTabActive: false });
    expect(streamSignal?.aborted).toBe(false);
    expect(portalKbService.subscribeWorkspaceEvents).toHaveBeenCalledTimes(1);

    // Operation terminates -> SSE stream closes and terminal alert is pushed
    act(() => {
      capturedOnEvent?.(
        makeEvent("op_active_1", "faq.md", {
          seq: 2,
          status: "SUCCEEDED",
          stage: "ACTIVE",
          stage_index: 4,
          doc_state: "ACTIVE",
          version: 1,
        })
      );
    });

    await waitFor(() => {
      expect(result.current.trackedOpIds).toEqual([]);
      expect(streamSignal?.aborted).toBe(true);
    });
    expect(pushAlert).toHaveBeenCalledWith("success", expect.stringContaining("faq.md"));
  });

  it("keeps one stable startVisibilityGuardedPoll timer and sends 1 batch POST per 2s tick for 20 tracked operations", async () => {
    vi.useFakeTimers();
    const pollSpy = vi.spyOn(visibilityPollModule, "startVisibilityGuardedPoll");

    const pushAlert = vi.fn();
    const clearAlertToasts = vi.fn();

    const { result } = renderHook(() =>
      usePortalKbLifecycle({
        userId: "u-owner",
        userRole: "owner",
        workspaceId: "ws-1",
        isKbTabActive: true,
        pushAlert,
        clearAlertToasts,
      })
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    // Enqueue 10 operations while SSE is disconnected -> starts 1 poll timer
    act(() => {
      for (let i = 0; i < 10; i += 1) {
        result.current.trackNewOperation(
          makeHandle(`op_${i}`, `doc-${i}.md`),
          `Uploading doc-${i}.md`
        );
      }
    });
    expect(pollSpy).toHaveBeenCalledTimes(1);

    // Enqueue 10 more operations -> timer must NOT restart
    act(() => {
      for (let i = 10; i < 20; i += 1) {
        result.current.trackNewOperation(
          makeHandle(`op_${i}`, `doc-${i}.md`),
          `Uploading doc-${i}.md`
        );
      }
    });
    expect(result.current.trackedOpIds).toHaveLength(20);
    expect(pollSpy).toHaveBeenCalledTimes(1);

    // Mock batch response: op_0 succeeds, op_1..op_18 running, op_19 missing/evicted
    const batchOps: Record<string, OperationEvent> = {
      op_0: makeEvent("op_0", "doc-0.md", {
        seq: 2,
        status: "SUCCEEDED",
        stage: "ACTIVE",
        stage_index: 4,
        doc_state: "ACTIVE",
        version: 1,
      }),
    };
    for (let i = 1; i < 19; i += 1) {
      batchOps[`op_${i}`] = makeEvent(`op_${i}`, `doc-${i}.md`, {
        seq: 1,
        status: "RUNNING",
      });
    }
    vi.mocked(portalKbService.getOperationsBatch).mockResolvedValueOnce({
      operations: batchOps,
      missing_op_ids: ["op_19"],
    });

    // Advance 1 tick (2s) -> exactly 1 batch POST with all 20 op IDs, 0 single getOperation calls
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });

    expect(portalKbService.getOperation).not.toHaveBeenCalled();
    expect(portalKbService.getOperationsBatch).toHaveBeenCalledTimes(1);
    expect(portalKbService.getOperationsBatch).toHaveBeenCalledWith(
      "ws-1",
      Array.from({ length: 20 }, (_, i) => `op_${i}`)
    );

    // op_0 (terminal) and op_19 (missing_op_ids) were pruned -> 18 remain, still 1 stable timer!
    expect(result.current.trackedOpIds).toHaveLength(18);
    expect(result.current.trackedOpIds).not.toContain("op_0");
    expect(result.current.trackedOpIds).not.toContain("op_19");
    expect(pollSpy).toHaveBeenCalledTimes(1);

    // Next tick evicts remaining 18 -> polling stops cleanly
    vi.mocked(portalKbService.getOperationsBatch).mockResolvedValueOnce({
      operations: {},
      missing_op_ids: Array.from({ length: 18 }, (_, i) => `op_${i + 1}`),
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });

    expect(portalKbService.getOperationsBatch).toHaveBeenCalledTimes(2);
    expect(result.current.trackedOpIds).toEqual([]);

    // Advance another 6s -> 0 further polls
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
    });
    expect(portalKbService.getOperationsBatch).toHaveBeenCalledTimes(2);
  });
});
