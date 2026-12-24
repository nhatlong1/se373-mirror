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
          event: "UPLOAD",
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
    expect(screen.queryByText("Chưa có sự kiện audit nào được ghi nhận.")).not.toBeInTheDocument();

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
    expect(await screen.findByText("UPLOAD")).toBeInTheDocument();
    expect(portalKbService.listAuditEvents).toHaveBeenCalledTimes(2);
    expect(portalKbService.getDocument).toHaveBeenCalledTimes(1);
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
});
