import { describe, expect, it } from "vitest";
import {
  applyOperationEventToDocuments,
  createInitialQueuedEvent,
  formatActiveOperationsBanner,
  formatChunkProgress,
  formatOperationErrorCode,
  formatOperationProgressSummary,
  formatOperationStep,
  formatTerminalOperationBanner,
  getOperationProgressPercent,
  getStageCountForKind,
  resolveDocumentPortalStatus,
} from "./portalStatus";
import { IndexDocumentEntry, OperationEvent, OperationHandle } from "@/types/portal";

function makeHandle(overrides: Partial<OperationHandle> = {}): OperationHandle {
  return {
    op_id: "op_1234567890abcdef",
    kind: "ingest",
    workspace_id: "ws-1",
    doc_id: "faq.md",
    status: "QUEUED",
    submitted_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

function makeEvent(overrides: Partial<OperationEvent> = {}): OperationEvent {
  return {
    op_id: "op_1234567890abcdef",
    parent_id: null,
    kind: "ingest",
    workspace_id: "ws-1",
    doc_id: "faq.md",
    seq: 1,
    at: "2026-01-01T00:00:05Z",
    status: "RUNNING",
    stage: "EMBEDDED",
    stage_index: 2,
    stage_count: 5,
    progress: [12, 40],
    failed_stage: null,
    error: null,
    doc_state: null,
    version: null,
    ...overrides,
  };
}

describe("portalStatus SSE helpers", () => {
  it("computes stage_count matching OperationKind in getStageCountForKind and createInitialQueuedEvent", () => {
    expect(getStageCountForKind("ingest")).toBe(5);
    expect(getStageCountForKind("INDEX")).toBe(5);
    expect(getStageCountForKind("rollback")).toBe(5);
    expect(getStageCountForKind("retract")).toBe(2);
    expect(getStageCountForKind("DELETE")).toBe(2);

    const retractQueued = createInitialQueuedEvent(makeHandle({ kind: "retract" }));
    expect(retractQueued.stage_count).toBe(2);
    expect(retractQueued.stage_index).toBe(0);
    expect(retractQueued.stage).toBe("ACCEPTED");

    const deleteQueued = createInitialQueuedEvent(makeHandle({ kind: "delete" }));
    expect(deleteQueued.stage_count).toBe(2);

    const ingestQueued = createInitialQueuedEvent(makeHandle({ kind: "ingest" }));
    expect(ingestQueued.stage_count).toBe(5);

    const rollbackQueued = createInitialQueuedEvent(makeHandle({ kind: "rollback" }));
    expect(rollbackQueued.stage_count).toBe(5);
  });

  it("formats step progression, chunk progress, and percentage accurately", () => {
    expect(formatOperationStep(0, 5)).toBe("Bước 1/5");
    expect(formatOperationStep(2, 5)).toBe("Bước 3/5");
    expect(formatOperationStep(1, 2)).toBe("Bước 2/2");
    expect(formatOperationStep(null, 5)).toBeNull();
    expect(formatOperationStep(0, 0)).toBeNull();

    expect(formatChunkProgress([12, 40])).toBe("12/40 đoạn");
    expect(formatChunkProgress([45, 40])).toBe("40/40 đoạn");
    expect(formatChunkProgress([0, 0])).toBeNull();
    expect(formatChunkProgress(null)).toBeNull();

    expect(getOperationProgressPercent(2, 5, [12, 40])).toBe(30);
    expect(getOperationProgressPercent(2, 5, null)).toBe(60);
    expect(getOperationProgressPercent(null, null, null)).toBeNull();

    expect(
      formatOperationProgressSummary({
        stage: "EMBEDDED",
        stageIndex: 2,
        stageCount: 5,
        progress: [12, 40],
      })
    ).toBe("Bước 3/5 · Tạo vector · 12/40 đoạn");
  });

  it("formats known and unknown OperationErrorCode values", () => {
    expect(formatOperationErrorCode("PARSE_FAILED")).toBe("Lỗi đọc nội dung");
    expect(formatOperationErrorCode("EMBED_REJECTED")).toBe("Từ chối tạo vector");
    expect(formatOperationErrorCode("CUSTOM_CODE")).toBe("CUSTOM_CODE");
    expect(formatOperationErrorCode(null)).toBeNull();
  });

  it("propagates stageIndex, stageCount, progress, and errorCode in resolveDocumentPortalStatus", () => {
    const runningResolved = resolveDocumentPortalStatus(
      { state: "STORED", updated_at: "2026-01-01T00:00:00Z" },
      makeEvent({ status: "RUNNING", stage: "EMBEDDED", stage_index: 2, stage_count: 5, progress: [8, 20] })
    );
    expect(runningResolved.status).toBe("indexing");
    expect(runningResolved.stageIndex).toBe(2);
    expect(runningResolved.stageCount).toBe(5);
    expect(runningResolved.progress).toEqual([8, 20]);

    const failedResolved = resolveDocumentPortalStatus(
      { state: "STORED", updated_at: "2026-01-01T00:00:00Z" },
      makeEvent({
        status: "FAILED",
        stage: "PARSED",
        failed_stage: "PARSED",
        error: { code: "PARSE_FAILED", message: "PDF corrupt" },
      })
    );
    expect(failedResolved.status).toBe("failed");
    expect(failedResolved.errorCode).toBe("PARSE_FAILED");
    expect(failedResolved.errorReason).toBe("PDF corrupt");
  });

  it("applies optimistic document row updates from doc_state and version", () => {
    const docs: IndexDocumentEntry[] = [
      {
        doc_id: "faq.md",
        doc_key: "key-faq",
        state: "STORED",
        active_version: 1,
        latest_version: 2,
        updated_at: "2026-01-01T00:00:00Z",
      },
    ];

    const activated = applyOperationEventToDocuments(
      docs,
      makeEvent({
        status: "SUCCEEDED",
        doc_state: "ACTIVE",
        version: 2,
        at: "2026-01-01T00:01:00Z",
      })
    );
    expect(activated[0].state).toBe("ACTIVE");
    expect(activated[0].active_version).toBe(2);
    expect(activated[0].latest_version).toBe(2);

    // Rollback to version 1 updates active_version to 1 while preserving latest_version 2
    const rolledBack = applyOperationEventToDocuments(
      activated,
      makeEvent({
        kind: "rollback",
        status: "SUCCEEDED",
        doc_state: "ACTIVE",
        version: 1,
        at: "2026-01-01T00:02:00Z",
      })
    );
    expect(rolledBack[0].active_version).toBe(1);
    expect(rolledBack[0].latest_version).toBe(2);

    // Delete resets active_version to 0
    const deleted = applyOperationEventToDocuments(
      rolledBack,
      makeEvent({
        kind: "delete",
        status: "SUCCEEDED",
        doc_state: "DELETED",
        at: "2026-01-01T00:03:00Z",
      })
    );
    expect(deleted[0].state).toBe("DELETED");
    expect(deleted[0].active_version).toBe(0);
  });

  it("summarizes single vs concurrent operations cleanly in opBanner", () => {
    const op1 = makeEvent({
      op_id: "op_11111111",
      doc_id: "faq.md",
      status: "RUNNING",
      stage: "EMBEDDED",
      stage_index: 2,
      stage_count: 5,
      progress: [12, 40],
    });
    const op2 = makeEvent({
      op_id: "op_22222222",
      doc_id: "pricing.pdf",
      status: "QUEUED",
      stage: "ACCEPTED",
      stage_index: 0,
      stage_count: 5,
      progress: null,
    });

    const single = formatActiveOperationsBanner([op1], op1);
    expect(single?.tone).toBe("info");
    expect(single?.message).toContain("faq.md");
    expect(single?.message).toContain("Bước 3/5");
    expect(single?.message).toContain("12/40 đoạn");

    const concurrent = formatActiveOperationsBanner([op1, op2], op1);
    expect(concurrent?.tone).toBe("info");
    expect(concurrent?.message).toContain("2 tác vụ");
    expect(concurrent?.message).toContain("1 đang chạy");
    expect(concurrent?.message).toContain("1 đang chờ");
    expect(concurrent?.message).toContain("faq.md");
    expect(concurrent?.message).toContain("12/40 đoạn");

    const failedBanner = formatTerminalOperationBanner(
      makeEvent({
        status: "FAILED",
        failed_stage: "EMBEDDED",
        error: { code: "EMBED_REJECTED", message: "Upstream 400" },
      }),
      1
    );
    expect(failedBanner.tone).toBe("error");
    expect(failedBanner.message).toContain("[EMBED_REJECTED]");
    expect(failedBanner.message).toContain("Upstream 400");
    expect(failedBanner.message).toContain("còn 1 tác vụ đang xử lý");
  });

  it("marks STORED documents with has_error=true as failed even before error details load", () => {
    const failedFromIndex = resolveDocumentPortalStatus({
      state: "STORED",
      updated_at: "2026-01-01T00:00:00Z",
      has_error: true,
    });
    expect(failedFromIndex.status).toBe("failed");

    const pendingFromIndex = resolveDocumentPortalStatus({
      state: "STORED",
      updated_at: "2026-01-01T00:00:00Z",
      has_error: false,
    });
    expect(pendingFromIndex.status).toBe("pending");

    const docs: IndexDocumentEntry[] = [
      {
        doc_id: "faq.md",
        doc_key: "key-faq",
        state: "STORED",
        active_version: 0,
        latest_version: 1,
        updated_at: "2026-01-01T00:00:00Z",
        has_error: false,
      },
    ];
    const afterFail = applyOperationEventToDocuments(
      docs,
      makeEvent({
        status: "FAILED",
        doc_state: "STORED",
        at: "2026-01-01T00:01:00Z",
      })
    );
    expect(afterFail[0].has_error).toBe(true);

    const afterSuccess = applyOperationEventToDocuments(
      afterFail,
      makeEvent({
        status: "SUCCEEDED",
        doc_state: "ACTIVE",
        version: 1,
        at: "2026-01-01T00:02:00Z",
      })
    );
    expect(afterSuccess[0].has_error).toBe(false);
  });

  it("upserts new document rows and patches existing rows in place from ev.document_entry while rejecting stale seq", () => {
    const initialDocs: IndexDocumentEntry[] = [
      {
        doc_id: "existing.md",
        doc_key: "key-existing",
        state: "ACTIVE",
        active_version: 1,
        latest_version: 1,
        updated_at: "2026-01-01T00:00:00Z",
        source_url: null,
        show_quote: true,
        has_error: false,
      },
    ];

    const storedEvent = makeEvent({
      op_id: "op_new_1",
      doc_id: "folder/new.md",
      seq: 3,
      at: "2026-01-01T00:01:00Z",
      status: "RUNNING",
      stage: "STORED",
      stage_index: 3,
      stage_count: 5,
      doc_state: "STORED",
      version: 1,
      document_entry: {
        doc_id: "folder/new.md",
        doc_key: "key-new",
        state: "STORED",
        active_version: 1,
        latest_version: 1,
        updated_at: "2026-01-01T00:01:00Z",
        source_url: "https://example.com/new",
        show_quote: false,
        has_error: false,
      },
    });

    // Insert brand-new document row
    const afterInsert = applyOperationEventToDocuments(initialDocs, storedEvent);
    expect(afterInsert).toHaveLength(2);
    expect(afterInsert[1]).toEqual({
      doc_id: "folder/new.md",
      doc_key: "key-new",
      state: "STORED",
      active_version: 1,
      latest_version: 1,
      updated_at: "2026-01-01T00:01:00Z",
      source_url: "https://example.com/new",
      show_quote: false,
      has_error: false,
    });

    // Patch existing row in place on terminal ACTIVE event
    const activeEvent = makeEvent({
      op_id: "op_new_1",
      doc_id: "folder/new.md",
      seq: 5,
      at: "2026-01-01T00:01:05Z",
      status: "SUCCEEDED",
      stage: "ACTIVE",
      stage_index: 4,
      stage_count: 5,
      doc_state: "ACTIVE",
      version: 1,
      document_entry: {
        doc_id: "folder/new.md",
        doc_key: "key-new",
        state: "ACTIVE",
        active_version: 1,
        latest_version: 1,
        updated_at: "2026-01-01T00:01:05Z",
        source_url: "https://example.com/new",
        show_quote: false,
        has_error: false,
      },
    });
    const afterActive = applyOperationEventToDocuments(afterInsert, activeEvent, storedEvent);
    expect(afterActive).toHaveLength(2);
    expect(afterActive[1].state).toBe("ACTIVE");
    expect(afterActive[1].updated_at).toBe("2026-01-01T00:01:05Z");

    // Identical event returns the same array reference (no unnecessary re-render)
    const afterDuplicate = applyOperationEventToDocuments(afterActive, activeEvent, activeEvent);
    expect(afterDuplicate).toBe(afterActive);

    // Out-of-order stale seq (seq 3 < seq 5) must be rejected and must NOT regress ACTIVE -> STORED
    const afterStale = applyOperationEventToDocuments(afterActive, storedEvent, activeEvent);
    expect(afterStale).toBe(afterActive);
    expect(afterStale[1].state).toBe("ACTIVE");
  });
});
