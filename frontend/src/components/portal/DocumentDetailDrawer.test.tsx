import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DocumentDetailDrawer } from "./DocumentDetailDrawer";
import { portalKbService } from "@/services/portalKbService";
import { DocumentManifest, OperationEvent } from "@/types/portal";

vi.mock("@/services/portalKbService", () => ({
  portalKbService: {
    getDocument: vi.fn(),
    listVersions: vi.fn(),
    listAuditEvents: vi.fn(),
    readVersionContent: vi.fn(),
    updateDocumentMetadata: vi.fn(),
  },
}));

const sampleManifest: DocumentManifest = {
  workspace_id: "ws-1",
  doc_id: "faq.md",
  doc_key: "key-faq",
  doc_type: "markdown",
  state: "STORED",
  latest_version: 1,
  latest_sha256: "abc123",
  active_version: 0,
  active_sha256: "",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

describe("DocumentDetailDrawer SSE progress and error code display", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(portalKbService.getDocument).mockResolvedValue(sampleManifest);
    vi.mocked(portalKbService.listVersions).mockResolvedValue([]);
    vi.mocked(portalKbService.listAuditEvents).mockResolvedValue([]);
    vi.mocked(portalKbService.readVersionContent).mockResolvedValue("hello");
  });

  it("renders step progression and chunk progress bar while indexing", async () => {
    const activeOp: OperationEvent = {
      op_id: "op_1111",
      kind: "ingest",
      workspace_id: "ws-1",
      doc_id: "faq.md",
      seq: 3,
      at: "2026-01-01T00:00:10Z",
      status: "RUNNING",
      stage: "EMBEDDED",
      stage_index: 2,
      stage_count: 5,
      progress: [12, 40],
    };

    render(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="faq.md"
        latestOp={activeOp}
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(screen.getByText(/Đang index · Bước 3\/5 · Tạo vector/)).toBeInTheDocument();
    });
    expect(screen.getByText("12/40 đoạn (30%)")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar", { name: /Tiến độ xử lý tài liệu/i });
    expect(bar).toHaveAttribute("aria-valuenow", "30");
  });

  it("renders structured OperationErrorCode and Vietnamese description on failed op", async () => {
    const failedOp: OperationEvent = {
      op_id: "op_2222",
      kind: "ingest",
      workspace_id: "ws-1",
      doc_id: "faq.md",
      seq: 4,
      at: "2026-01-01T00:00:15Z",
      status: "FAILED",
      stage: "EMBEDDED",
      stage_index: 2,
      stage_count: 5,
      failed_stage: "EMBEDDED",
      error: {
        code: "EMBED_REJECTED",
        message: "Embedding endpoint rejected payload",
      },
    };

    render(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="faq.md"
        latestOp={failedOp}
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(screen.getByText("EMBED_REJECTED")).toBeInTheDocument();
    });
    expect(screen.getByText(/Từ chối tạo vector/)).toBeInTheDocument();
    expect(screen.getByText(/Embedding endpoint rejected payload/)).toBeInTheDocument();
  });

  it("renders ErrorRetryState when getDocument fails and retries loading on click", async () => {
    vi.mocked(portalKbService.getDocument)
      .mockRejectedValueOnce(new Error("Lỗi tải manifest"))
      .mockResolvedValueOnce(sampleManifest);

    render(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="faq.md"
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );

    expect(await screen.findByRole("alert")).toHaveTextContent("Lỗi tải manifest");
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));

    expect(await screen.findByText("Thông tin chung")).toBeInTheDocument();
    expect(portalKbService.getDocument).toHaveBeenCalledTimes(2);
  });

  it("keeps metadata visible and renders targeted retryable errors when listVersions, listAuditEvents, or readVersionContent fail", async () => {
    vi.mocked(portalKbService.listVersions)
      .mockRejectedValueOnce(new Error("Lỗi tải phiên bản"))
      .mockResolvedValueOnce([
        {
          doc_id: "faq.md",
          doc_key: "key-faq",
          version: 1,
          filename: "faq.md",
          doc_type: "markdown",
          title: "FAQ",
          size_bytes: 120,
          sha256: "abc123",
          content_key: "ws-1/faq.md/v1",
          created_by: "owner_demo",
          created_at: "2026-01-01T00:00:00Z",
        },
      ]);
    vi.mocked(portalKbService.listAuditEvents)
      .mockRejectedValueOnce(new Error("Lỗi tải audit"))
      .mockResolvedValueOnce([
        {
          event_id: "evt-1",
          event: "INGEST",
          doc_id: "faq.md",
          version: 1,
          sha256: "abc123",
          from_state: "NONE",
          to_state: "STORED",
          actor: "owner_demo",
          at: "2026-01-01T00:00:00Z",
          detail: {},
        },
      ]);
    vi.mocked(portalKbService.readVersionContent)
      .mockRejectedValueOnce(new Error("Lỗi đọc nội dung"))
      .mockResolvedValueOnce("# Nội dung FAQ đã khôi phục");

    render(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="faq.md"
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );

    // Metadata stays visible even though sub-fetches failed
    expect(await screen.findByText("Thông tin chung")).toBeInTheDocument();
    expect(await screen.findByText(/Lỗi tải phiên bản/)).toBeInTheDocument();
    expect(screen.getByText(/Lỗi đọc nội dung/)).toBeInTheDocument();
    expect(screen.getByText(/Lỗi tải audit/)).toBeInTheDocument();
    expect(screen.queryByText("Chưa có bản ghi phiên bản")).not.toBeInTheDocument();
    expect(screen.queryByText("Chưa có hoạt động nào được ghi nhận.")).not.toBeInTheDocument();

    const retryButtons = screen.getAllByRole("button", { name: "Thử lại" });
    expect(retryButtons).toHaveLength(3);

    // Retry versions only
    fireEvent.click(retryButtons[0]);
    expect(await screen.findByText("v1")).toBeInTheDocument();
    expect(portalKbService.getDocument).toHaveBeenCalledTimes(1);
    expect(portalKbService.listVersions).toHaveBeenCalledTimes(2);

    // Retry content preview only
    const remainingRetryAfterVersions = screen.getAllByRole("button", { name: "Thử lại" });
    fireEvent.click(remainingRetryAfterVersions[0]);
    expect(await screen.findByText("# Nội dung FAQ đã khôi phục")).toBeInTheDocument();
    expect(portalKbService.readVersionContent).toHaveBeenCalledTimes(2);

    // Retry audit events only
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));
    expect(await screen.findByText("Tải lên")).toBeInTheDocument();
    expect(portalKbService.listAuditEvents).toHaveBeenCalledTimes(2);
    expect(portalKbService.getDocument).toHaveBeenCalledTimes(1);
  });

  it("renders Vietnamese labels and folds SHA-256 hashes and raw audit transitions behind Chi tiết kỹ thuật", async () => {
    const sampleSha256 = "abcdef1234567890abcdef1234567890"; // pragma: allowlist secret
    vi.mocked(portalKbService.getDocument).mockResolvedValue({
      ...sampleManifest,
      state: "ACTIVE",
      active_version: 2,
      latest_version: 2,
      active_sha256: sampleSha256,
      latest_sha256: sampleSha256,
    });
    vi.mocked(portalKbService.listVersions).mockResolvedValue([
      {
        doc_id: "faq.md",
        doc_key: "key-faq",
        version: 2,
        filename: "faq.md",
        doc_type: "markdown",
        title: "FAQ",
        sha256: sampleSha256,
        content_key: "ws-1/faq.md/v2",
        size_bytes: 2048,
        created_at: "2026-01-02T00:00:00Z",
        created_by: "owner_mocmien",
      },
      {
        doc_id: "faq.md",
        doc_key: "key-faq",
        version: 1,
        filename: "faq.md",
        doc_type: "markdown",
        title: "FAQ",
        sha256: "11111122222233334444555566667777",
        content_key: "ws-1/faq.md/v1",
        size_bytes: 1024,
        created_at: "2026-01-01T00:00:00Z",
        created_by: "owner_mocmien",
      },
    ]);
    vi.mocked(portalKbService.listAuditEvents).mockResolvedValue([
      {
        event_id: "ev-1",
        doc_id: "faq.md",
        event: "INGEST",
        version: 2,
        actor: "owner_mocmien",
        from_state: "STORED",
        to_state: "ACTIVE",
        at: "2026-01-02T00:00:00Z",
        sha256: sampleSha256,
        detail: {},
      },
    ]);

    render(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="faq.md"
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );

    expect(await screen.findByText("Đã index (Đang hoạt động)")).toBeInTheDocument();
    expect(screen.getByText("Đang áp dụng")).toBeInTheDocument();
    expect(screen.getByText("Phiên bản cũ")).toBeInTheDocument();
    expect(screen.getByText("Tải lên")).toBeInTheDocument();

    // SHA-256 and raw from_state/to_state are hidden by default
    expect(screen.queryByText(/abcdef123456/)).not.toBeInTheDocument();
    expect(screen.queryByText(/STORED → ACTIVE/)).not.toBeInTheDocument();

    // Expand Chi tiết kỹ thuật disclosures to reveal SHA-256 and raw audit states
    const disclosures = screen.getAllByRole("button", { name: /Chi tiết kỹ thuật/i });
    disclosures.forEach((btn) => fireEvent.click(btn));

    expect(screen.getAllByText(/abcdef123456/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/STORED → ACTIVE/)).toBeInTheDocument();
  });

  it("shows 'Chỉnh sửa nội dung' quick action for non-deleted editable text docs and hides it for PDF or deleted docs", async () => {
    const onEditClick = vi.fn();
    const { rerender } = render(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="faq.md"
        onEditClick={onEditClick}
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );

    const editBtn = await screen.findByRole("button", { name: /Chỉnh sửa nội dung/i });
    fireEvent.click(editBtn);
    expect(onEditClick).toHaveBeenCalledWith("faq.md", {
      activeVersion: 0,
      latestVersion: 1,
    });

    // Non-editable PDF doc -> hides edit button
    vi.mocked(portalKbService.getDocument).mockResolvedValueOnce({
      ...sampleManifest,
      doc_id: "brochure.pdf",
      doc_type: "pdf",
      state: "ACTIVE",
    });
    rerender(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="brochure.pdf"
        onEditClick={onEditClick}
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );
    await waitFor(() => {
      expect(screen.getByText("brochure.pdf")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /Chỉnh sửa nội dung/i })).not.toBeInTheDocument();

    // Deleted text doc -> hides quick actions including edit button
    vi.mocked(portalKbService.getDocument).mockResolvedValueOnce({
      ...sampleManifest,
      doc_id: "deleted.txt",
      state: "DELETED",
    });
    rerender(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="deleted.txt"
        onEditClick={onEditClick}
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );
    await waitFor(() => {
      expect(screen.getByText("deleted.txt")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /Chỉnh sửa nội dung/i })).not.toBeInTheDocument();
  });

  it("calls readVersionContent immediately after getDocument resolves while listVersions and listAuditEvents remain pending", async () => {
    let resolveVersions!: (value: unknown[]) => void;
    let resolveAudit!: (value: unknown[]) => void;

    vi.mocked(portalKbService.getDocument).mockResolvedValue({
      ...sampleManifest,
      state: "ACTIVE",
      active_version: 3,
      latest_version: 3,
    });
    vi.mocked(portalKbService.listVersions).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveVersions = resolve as (value: unknown[]) => void;
        })
    );
    vi.mocked(portalKbService.listAuditEvents).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveAudit = resolve as (value: unknown[]) => void;
        })
    );
    vi.mocked(portalKbService.readVersionContent).mockResolvedValue("# Immediate Preview Content");

    render(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="faq.md"
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );

    // Content preview is fetched and rendered immediately while versions & audit are still pending
    expect(await screen.findByText("# Immediate Preview Content")).toBeInTheDocument();
    expect(portalKbService.readVersionContent).toHaveBeenCalledTimes(1);
    expect(portalKbService.readVersionContent).toHaveBeenCalledWith("ws-1", "faq.md", 3);
    expect(screen.getByText("Đang tải lịch sử phiên bản...")).toBeInTheDocument();
    expect(screen.getByText("Đang tải nhật ký hoạt động...")).toBeInTheDocument();

    // Resolving versions and audit later populates each section independently
    resolveVersions([
      {
        doc_id: "faq.md",
        doc_key: "key-faq",
        version: 3,
        filename: "faq.md",
        doc_type: "markdown",
        title: "FAQ v3",
        size_bytes: 256,
        sha256: "abc123",
        content_key: "ws-1/faq.md/v3",
        created_by: "owner_demo",
        created_at: "2026-01-03T00:00:00Z",
      },
    ]);
    resolveAudit([
      {
        event_id: "evt-3",
        event: "INGEST",
        doc_id: "faq.md",
        version: 3,
        sha256: "abc123",
        from_state: "NONE",
        to_state: "ACTIVE",
        actor: "owner_demo",
        at: "2026-01-03T00:00:00Z",
        detail: {},
      },
    ]);

    expect(await screen.findByText("Lịch sử phiên bản (1)")).toBeInTheDocument();
    expect(await screen.findByText("Nhật ký hoạt động (1)")).toBeInTheDocument();
  });

  it("ignores stale versions and audit responses after switching to another document", async () => {
    let resolveOldVersions!: (value: unknown[]) => void;
    let resolveOldAudit!: (value: unknown[]) => void;

    vi.mocked(portalKbService.getDocument)
      .mockResolvedValueOnce({ ...sampleManifest, doc_id: "old.md", active_version: 1, latest_version: 1 })
      .mockResolvedValueOnce({ ...sampleManifest, doc_id: "new.md", active_version: 2, latest_version: 2 });

    vi.mocked(portalKbService.listVersions)
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveOldVersions = resolve as (value: unknown[]) => void;
          })
      )
      .mockResolvedValueOnce([
        {
          doc_id: "new.md",
          doc_key: "key-new",
          version: 2,
          filename: "new.md",
          doc_type: "markdown",
          title: "New",
          size_bytes: 512,
          sha256: "newsha",
          content_key: "ws-1/new.md/v2",
          created_by: "new_author",
          created_at: "2026-01-02T00:00:00Z",
        },
      ]);

    vi.mocked(portalKbService.listAuditEvents)
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveOldAudit = resolve as (value: unknown[]) => void;
          })
      )
      .mockResolvedValueOnce([]);

    vi.mocked(portalKbService.readVersionContent)
      .mockResolvedValueOnce("old content")
      .mockResolvedValueOnce("new content");

    const { rerender } = render(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="old.md"
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );

    expect(await screen.findByText("old content")).toBeInTheDocument();

    rerender(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="new.md"
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );

    expect(await screen.findByText("new content")).toBeInTheDocument();
    expect((await screen.findAllByText("new_author")).length).toBeGreaterThanOrEqual(1);

    // Late resolution of old.md requests must not overwrite new.md state
    resolveOldVersions([
      {
        doc_id: "old.md",
        doc_key: "key-old",
        version: 1,
        filename: "old.md",
        doc_type: "markdown",
        title: "Old",
        size_bytes: 64,
        sha256: "oldsha",
        content_key: "ws-1/old.md/v1",
        created_by: "stale_author",
        created_at: "2026-01-01T00:00:00Z",
      },
    ]);
    resolveOldAudit([
      {
        event_id: "stale-evt",
        event: "DELETE",
        doc_id: "old.md",
        version: 1,
        sha256: "oldsha",
        from_state: "ACTIVE",
        to_state: "DELETED",
        actor: "stale_actor",
        at: "2026-01-01T00:00:00Z",
        detail: {},
      },
    ]);

    await waitFor(() => {
      expect(screen.queryByText("stale_author")).not.toBeInTheDocument();
      expect(screen.queryByText("stale_actor")).not.toBeInTheDocument();
    });
    expect(screen.getAllByText("new_author").length).toBeGreaterThanOrEqual(1);
  });

  it("loads more audit events up to 200 and disables load-more at 200 or when fewer than limit events return", async () => {
    const makeAuditEvents = (count: number, docId = "faq.md") =>
      Array.from({ length: count }, (_, idx) => ({
        event_id: `${docId}-evt-${idx + 1}`,
        event: "INGEST",
        doc_id: docId,
        version: idx + 1,
        sha256: "abc123",
        from_state: "NONE",
        to_state: "ACTIVE",
        actor: "owner_demo",
        at: "2026-01-01T00:00:00Z",
        detail: {},
      }));

    vi.mocked(portalKbService.listAuditEvents)
      .mockResolvedValueOnce(makeAuditEvents(50))
      .mockResolvedValueOnce(makeAuditEvents(100))
      .mockResolvedValueOnce(makeAuditEvents(150))
      .mockResolvedValueOnce(makeAuditEvents(200));

    const { rerender } = render(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="faq.md"
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );

    expect(await screen.findByText("Nhật ký hoạt động (50)")).toBeInTheDocument();
    expect(portalKbService.listAuditEvents).toHaveBeenLastCalledWith("ws-1", "faq.md", 50);

    fireEvent.click(screen.getByRole("button", { name: /Tải thêm nhật ký/i }));
    expect(await screen.findByText("Nhật ký hoạt động (100)")).toBeInTheDocument();
    expect(portalKbService.listAuditEvents).toHaveBeenLastCalledWith("ws-1", "faq.md", 100);

    fireEvent.click(screen.getByRole("button", { name: /Tải thêm nhật ký/i }));
    expect(await screen.findByText("Nhật ký hoạt động (150)")).toBeInTheDocument();
    expect(portalKbService.listAuditEvents).toHaveBeenLastCalledWith("ws-1", "faq.md", 150);

    fireEvent.click(screen.getByRole("button", { name: /Tải thêm nhật ký/i }));
    expect(await screen.findByText("Nhật ký hoạt động (200)")).toBeInTheDocument();
    expect(portalKbService.listAuditEvents).toHaveBeenLastCalledWith("ws-1", "faq.md", 200);

    // At 200 events, load-more button must be disabled
    expect(screen.getByRole("button", { name: /Đã đạt tối đa \(200\)/i })).toBeDisabled();

    // Switching docId resets auditLimit back to 50; returning fewer than 50 disables load-more
    vi.mocked(portalKbService.listAuditEvents).mockResolvedValueOnce(makeAuditEvents(12, "other.md"));
    rerender(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="other.md"
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );

    expect(await screen.findByText("Nhật ký hoạt động (12)")).toBeInTheDocument();
    expect(portalKbService.listAuditEvents).toHaveBeenLastCalledWith("ws-1", "other.md", 50);
    expect(screen.getByRole("button", { name: /Tải thêm nhật ký/i })).toBeDisabled();
  });

  it("ignores stale load-more audit responses when docId changes during refetch", async () => {
    const makeAuditEvents = (count: number, docId: string, actor: string) =>
      Array.from({ length: count }, (_, idx) => ({
        event_id: `${docId}-evt-${idx + 1}`,
        event: "INGEST",
        doc_id: docId,
        version: idx + 1,
        sha256: "abc123",
        from_state: "NONE",
        to_state: "ACTIVE",
        actor,
        at: "2026-01-01T00:00:00Z",
        detail: {},
      }));

    let resolveLoadMore!: (value: ReturnType<typeof makeAuditEvents>) => void;

    vi.mocked(portalKbService.listAuditEvents)
      .mockResolvedValueOnce(makeAuditEvents(50, "doc-a.md", "actor_a"))
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveLoadMore = resolve;
          })
      )
      .mockResolvedValueOnce(makeAuditEvents(2, "doc-b.md", "actor_b"));

    const { rerender } = render(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="doc-a.md"
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );

    expect(await screen.findByText("Nhật ký hoạt động (50)")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Tải thêm nhật ký/i }));

    rerender(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="doc-b.md"
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );

    expect(await screen.findByText("Nhật ký hoạt động (2)")).toBeInTheDocument();
    expect(screen.getAllByText("actor_b").length).toBeGreaterThanOrEqual(1);

    resolveLoadMore(makeAuditEvents(100, "doc-a.md", "stale_load_more_actor"));

    await waitFor(() => {
      expect(screen.queryByText("stale_load_more_actor")).not.toBeInTheDocument();
    });
    expect(screen.getByText("Nhật ký hoạt động (2)")).toBeInTheDocument();
  });
});
