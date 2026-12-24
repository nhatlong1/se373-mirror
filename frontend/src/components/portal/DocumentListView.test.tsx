import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { DocumentListView } from "./DocumentListView";
import { IndexDocumentEntry, OperationEvent } from "@/types/portal";

const baseProps = {
  loading: false,
  error: null,
  onRefresh: vi.fn(),
  onOpenUpload: vi.fn(),
  onOpenDirectoryIngest: vi.fn(),
  onReconcile: vi.fn(),
  reconciling: false,
  onSelectDoc: vi.fn(),
  onUploadNewVersion: vi.fn(),
  onReindexDoc: vi.fn(),
  onRetractDoc: vi.fn(),
  onDeleteDoc: vi.fn(),
  onCancelOperation: vi.fn(),
};

describe("DocumentListView SSE progress and error details", () => {
  it("renders step progression, stage label, and chunk progress bar during indexing", () => {
    const docs: IndexDocumentEntry[] = [
      {
        doc_id: "faq.md",
        doc_key: "key-faq",
        state: "STORED",
        active_version: 0,
        latest_version: 1,
        updated_at: "2026-01-01T00:00:00Z",
      },
    ];
    const latestOps: Record<string, OperationEvent> = {
      "faq.md": {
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
      },
    };

    render(
      <DocumentListView
        {...baseProps}
        documents={docs}
        latestOpsByDocId={latestOps}
      />
    );

    expect(screen.getByText(/Bước 3\/5 · Tạo vector/)).toBeInTheDocument();
    expect(screen.getByText("12/40 đoạn")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar", { name: /Tiến độ index faq\.md/i });
    expect(bar).toHaveAttribute("aria-valuenow", "30");
  });

  it("renders structured OperationErrorCode and reason on failed document", () => {
    const docs: IndexDocumentEntry[] = [
      {
        doc_id: "broken.pdf",
        doc_key: "key-broken",
        state: "STORED",
        active_version: 0,
        latest_version: 1,
        updated_at: "2026-01-01T00:00:00Z",
      },
    ];
    const latestOps: Record<string, OperationEvent> = {
      "broken.pdf": {
        op_id: "op_2222",
        kind: "ingest",
        workspace_id: "ws-1",
        doc_id: "broken.pdf",
        seq: 2,
        at: "2026-01-01T00:00:10Z",
        status: "FAILED",
        stage: "PARSED",
        stage_index: 1,
        stage_count: 5,
        failed_stage: "PARSED",
        error: {
          code: "PARSE_FAILED",
          message: "Không thể giải mã PDF",
        },
      },
    };

    render(
      <DocumentListView
        {...baseProps}
        documents={docs}
        latestOpsByDocId={latestOps}
      />
    );

    expect(screen.getByText("Lỗi index")).toBeInTheDocument();
    expect(screen.getByText("PARSE_FAILED")).toBeInTheDocument();
    expect(screen.getByText(/Không thể giải mã PDF/)).toBeInTheDocument();
  });
});
