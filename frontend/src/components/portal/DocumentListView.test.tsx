import React from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { IndexDocumentEntry, OperationEvent } from "@/types/portal";
import * as portalStatus from "@/components/portal/portalStatus";
import { DocumentListView } from "./DocumentListView";

const DOCUMENTS: IndexDocumentEntry[] = [
  {
    doc_key: "key-1",
    doc_id: "chinh-sach-doi-tra.pdf",
    state: "ACTIVE",
    active_version: 2,
    latest_version: 2,
    updated_at: "2026-01-10T08:30:00Z",
  },
  {
    doc_key: "key-2",
    doc_id: "bang-gia-2026.xlsx",
    state: "ACTIVE",
    active_version: 1,
    latest_version: 1,
    updated_at: "2026-01-11T09:00:00Z",
  },
];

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

function renderList(overrides: Partial<React.ComponentProps<typeof DocumentListView>> = {}) {
  return render(
    <DocumentListView
      {...baseProps}
      documents={DOCUMENTS}
      {...overrides}
    />
  );
}

describe("DocumentListView RowActionMenu", () => {
  it("labels each row trigger with its document name and supports full keyboard menu navigation", () => {
    const onSelectDoc = vi.fn();
    renderList({ onSelectDoc });

    const trigger1 = screen.getByRole("button", {
      name: "Thao tác cho chinh-sach-doi-tra.pdf",
    });
    const trigger2 = screen.getByRole("button", {
      name: "Thao tác cho bang-gia-2026.xlsx",
    });
    expect(trigger1).toBeInTheDocument();
    expect(trigger2).toBeInTheDocument();

    // Open with ArrowDown -> focuses first menuitem
    trigger1.focus();
    fireEvent.keyDown(trigger1, { key: "ArrowDown" });

    const menu = screen.getByRole("menu", {
      name: "Thao tác cho chinh-sach-doi-tra.pdf",
    });
    expect(trigger1).toHaveAttribute("aria-expanded", "true");
    expect(trigger1).toHaveAttribute("aria-controls", menu.getAttribute("id"));

    const items = screen.getAllByRole("menuitem");
    expect(items.length).toBeGreaterThan(2);
    expect(items[0]).toHaveFocus();
    expect(items[0]).toHaveAttribute("tabindex", "0");
    expect(items[1]).toHaveAttribute("tabindex", "-1");

    // ArrowDown moves focus and roving tabIndex
    fireEvent.keyDown(menu, { key: "ArrowDown" });
    expect(items[1]).toHaveFocus();
    expect(items[1]).toHaveAttribute("tabindex", "0");
    expect(items[0]).toHaveAttribute("tabindex", "-1");

    // End moves to last item
    fireEvent.keyDown(menu, { key: "End" });
    expect(items[items.length - 1]).toHaveFocus();

    // ArrowDown wraps to first item
    fireEvent.keyDown(menu, { key: "ArrowDown" });
    expect(items[0]).toHaveFocus();

    // ArrowUp wraps to last item
    fireEvent.keyDown(menu, { key: "ArrowUp" });
    expect(items[items.length - 1]).toHaveFocus();

    // Home moves back to first item
    fireEvent.keyDown(menu, { key: "Home" });
    expect(items[0]).toHaveFocus();

    // Escape closes menu and restores focus to trigger
    fireEvent.keyDown(menu, { key: "Escape" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(trigger1).toHaveAttribute("aria-expanded", "false");
    expect(trigger1).toHaveFocus();
  });

  it("opens on last item with ArrowUp and closes on Tab", () => {
    renderList();

    const trigger = screen.getByRole("button", {
      name: "Thao tác cho bang-gia-2026.xlsx",
    });
    trigger.focus();
    fireEvent.keyDown(trigger, { key: "ArrowUp" });

    const menu = screen.getByRole("menu", {
      name: "Thao tác cho bang-gia-2026.xlsx",
    });
    const items = screen.getAllByRole("menuitem");
    expect(items[items.length - 1]).toHaveFocus();

    fireEvent.keyDown(menu, { key: "Tab" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });
});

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

    expect(within(screen.getByRole("table")).getByText("Lỗi index")).toBeInTheDocument();
    expect(screen.getByText("PARSE_FAILED")).toBeInTheDocument();
    expect(screen.getByText(/Không thể giải mã PDF/)).toBeInTheDocument();
  });

  it("exposes programmatic labels on the search input and filter selects", () => {
    renderList();

    expect(screen.getByLabelText("Tìm kiếm tài liệu theo tên")).toBeInTheDocument();
    expect(screen.getByLabelText("Lọc theo định dạng tài liệu").tagName).toBe("SELECT");
    const statusSelect = screen.getByLabelText("Lọc theo trạng thái tài liệu");
    expect(statusSelect.tagName).toBe("SELECT");

    const optionTexts = Array.from(statusSelect.querySelectorAll("option")).map((o) => o.textContent);
    expect(optionTexts.join(" ")).not.toMatch(/\((ACTIVE|STORED|RUNNING|FAILED)\)/);
  });

  it("renders Chưa áp dụng instead of Chưa active for documents with no active version", () => {
    renderList({
      documents: [
        {
          doc_key: "key-pending",
          doc_id: "nhap.md",
          state: "STORED",
          active_version: 0,
          latest_version: 1,
          updated_at: "2026-01-11T09:00:00Z",
        },
      ],
    });

    expect(screen.getByText("Chưa áp dụng")).toBeInTheDocument();
    expect(screen.queryByText("Chưa active")).not.toBeInTheDocument();
  });
});

describe("DocumentListView inline edit gating and secondary overflow menu", () => {
  it("shows 'Chỉnh sửa nội dung' only for non-deleted editable text docs (.txt, .md, .markdown, .html)", () => {
    const onEditDoc = vi.fn();
    const docs: IndexDocumentEntry[] = [
      {
        doc_key: "k1",
        doc_id: "faq.md",
        state: "ACTIVE",
        active_version: 1,
        latest_version: 1,
        updated_at: "2026-01-10T08:30:00Z",
      },
      {
        doc_key: "k2",
        doc_id: "deleted.txt",
        state: "DELETED",
        active_version: 0,
        latest_version: 1,
        updated_at: "2026-01-10T08:30:00Z",
      },
      {
        doc_key: "k3",
        doc_id: "prices.csv",
        state: "ACTIVE",
        active_version: 1,
        latest_version: 1,
        updated_at: "2026-01-10T08:30:00Z",
      },
      {
        doc_key: "k4",
        doc_id: "brochure.pdf",
        state: "ACTIVE",
        active_version: 1,
        latest_version: 1,
        updated_at: "2026-01-10T08:30:00Z",
      },
    ];

    renderList({ documents: docs, onEditDoc });

    // Editable active markdown doc -> shows edit action and invokes callback
    fireEvent.click(screen.getByRole("button", { name: "Thao tác cho faq.md" }));
    const editItem = screen.getByRole("menuitem", { name: "Chỉnh sửa nội dung" });
    fireEvent.click(editItem);
    expect(onEditDoc).toHaveBeenCalledWith("faq.md");

    // Deleted text doc -> hides edit action
    fireEvent.click(screen.getByRole("button", { name: "Thao tác cho deleted.txt" }));
    expect(screen.queryByRole("menuitem", { name: "Chỉnh sửa nội dung" })).not.toBeInTheDocument();

    // CSV doc -> hides edit action
    fireEvent.click(screen.getByRole("button", { name: "Thao tác cho prices.csv" }));
    expect(screen.queryByRole("menuitem", { name: "Chỉnh sửa nội dung" })).not.toBeInTheDocument();

    // PDF doc -> hides edit action
    fireEvent.click(screen.getByRole("button", { name: "Thao tác cho brochure.pdf" }));
    expect(screen.queryByRole("menuitem", { name: "Chỉnh sửa nội dung" })).not.toBeInTheDocument();
  });

  it("places 'Đồng bộ lại' inside the secondary toolbar overflow menu", () => {
    const onReconcile = vi.fn();
    renderList({ onReconcile });

    // Not rendered directly as a top-level button
    expect(screen.queryByRole("button", { name: /Đồng bộ lại/i })).not.toBeInTheDocument();

    // Accessible inside secondary overflow menu
    const overflowBtn = screen.getByRole("button", { name: "Thao tác khác" });
    expect(overflowBtn).toHaveAttribute("aria-haspopup", "menu");
    fireEvent.click(overflowBtn);

    const reconcileItem = screen.getByRole("menuitem", { name: /Đồng bộ lại/i });
    fireEvent.click(reconcileItem);
    expect(onReconcile).toHaveBeenCalledTimes(1);
  });

  it("shows a per-row pending badge and disables repeat delete clicks while a document is deleting", () => {
    const onDeleteDoc = vi.fn();
    renderList({
      documents: [
        {
          doc_key: "k1",
          doc_id: "policy.md",
          state: "ACTIVE",
          active_version: 1,
          latest_version: 1,
          updated_at: "2026-01-10T08:30:00Z",
        },
      ],
      deletingDocIds: { "policy.md": true },
      onDeleteDoc,
    });

    expect(screen.getByText("Đang xóa...")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Thao tác cho policy.md" }));
    const deleteItem = screen.getByRole("menuitem", { name: "Đang xóa..." });
    expect(deleteItem).toBeDisabled();
    fireEvent.click(deleteItem);
    expect(onDeleteDoc).not.toHaveBeenCalled();
  });
});

describe("DocumentListView memoized filtering and filter short-circuiting", () => {
  it("filters documents accurately by search term, format, and status", () => {
    const docs: IndexDocumentEntry[] = [
      {
        doc_key: "k1",
        doc_id: "policy-2026.pdf",
        state: "ACTIVE",
        active_version: 1,
        latest_version: 1,
        updated_at: "2026-01-10T08:30:00Z",
      },
      {
        doc_key: "k2",
        doc_id: "prices-2026.xlsx",
        state: "STORED",
        active_version: 0,
        latest_version: 1,
        updated_at: "2026-01-10T08:30:00Z",
        has_error: true,
      },
      {
        doc_key: "k3",
        doc_id: "faq-guide.md",
        state: "ACTIVE",
        active_version: 1,
        latest_version: 1,
        updated_at: "2026-01-10T08:30:00Z",
      },
    ];

    renderList({
      documents: docs,
      lastErrorsByDocId: {
        "prices-2026.xlsx": {
          stage: "PARSED",
          message: "Bad sheet",
          at: "2026-01-10T08:31:00Z",
        },
      },
    });

    // Search filter
    const searchInput = screen.getByLabelText("Tìm kiếm tài liệu theo tên");
    fireEvent.change(searchInput, { target: { value: "2026" } });
    expect(screen.getByText("policy-2026.pdf")).toBeInTheDocument();
    expect(screen.getByText("prices-2026.xlsx")).toBeInTheDocument();
    expect(screen.queryByText("faq-guide.md")).not.toBeInTheDocument();

    // Format filter
    const formatSelect = screen.getByLabelText("Lọc theo định dạng tài liệu");
    fireEvent.change(formatSelect, { target: { value: "pdf" } });
    expect(screen.getByText("policy-2026.pdf")).toBeInTheDocument();
    expect(screen.queryByText("prices-2026.xlsx")).not.toBeInTheDocument();

    // Reset format and search, filter by status = failed
    fireEvent.change(formatSelect, { target: { value: "all" } });
    fireEvent.change(searchInput, { target: { value: "" } });
    const statusSelect = screen.getByLabelText("Lọc theo trạng thái tài liệu");
    fireEvent.change(statusSelect, { target: { value: "failed" } });
    expect(screen.getByText("prices-2026.xlsx")).toBeInTheDocument();
    expect(screen.queryByText("policy-2026.pdf")).not.toBeInTheDocument();
    expect(screen.queryByText("faq-guide.md")).not.toBeInTheDocument();
  });

  it("skips getFormatGroup and resolveDocumentPortalStatus during filtering when filters are 'all' and skips refiltering on unrelated prop changes", () => {
    const manyDocs: IndexDocumentEntry[] = Array.from({ length: 25 }, (_, i) => ({
      doc_key: `key-${i}`,
      doc_id: i < 5 ? `manual-${i}.pdf` : `note-${i}.md`,
      state: "ACTIVE",
      active_version: 1,
      latest_version: 1,
      updated_at: "2026-01-10T08:30:00Z",
    }));
    const latestOps: Record<string, OperationEvent> = {};
    const lastErrors = {};

    const formatSpy = vi.spyOn(portalStatus, "getFormatGroup");
    const statusSpy = vi.spyOn(portalStatus, "resolveDocumentPortalStatus");

    const { rerender } = render(
      <DocumentListView
        {...baseProps}
        documents={manyDocs}
        latestOpsByDocId={latestOps}
        lastErrorsByDocId={lastErrors}
      />
    );

    // Default pageSize is 10: with filters at "all", helpers only run for the 10 visible rows (not all 25 docs)
    expect(formatSpy).toHaveBeenCalledTimes(10);
    expect(statusSpy).toHaveBeenCalledTimes(10);

    // Switch to formatFilter="pdf" (5 matching docs out of 25)
    formatSpy.mockClear();
    statusSpy.mockClear();
    fireEvent.change(screen.getByLabelText("Lọc theo định dạng tài liệu"), {
      target: { value: "pdf" },
    });
    // 25 filter checks + 5 visible row renders = 30 format calls; statusFilter is still "all" -> only 5 row renders
    expect(formatSpy).toHaveBeenCalledTimes(30);
    expect(statusSpy).toHaveBeenCalledTimes(5);

    // Re-render with unrelated prop changes (reconciling, onRefresh) while filter inputs are unchanged
    formatSpy.mockClear();
    statusSpy.mockClear();
    rerender(
      <DocumentListView
        {...baseProps}
        documents={manyDocs}
        latestOpsByDocId={latestOps}
        lastErrorsByDocId={lastErrors}
        reconciling={true}
        onRefresh={vi.fn()}
      />
    );

    // Memoized filteredDocs skips the 25-item filter pass: only the 5 visible rows call the helpers
    expect(formatSpy).toHaveBeenCalledTimes(5);
    expect(statusSpy).toHaveBeenCalledTimes(5);

    formatSpy.mockRestore();
    statusSpy.mockRestore();
  });

  it("skips docs.filter completely on default filters and unrelated parent renders", () => {
    const formatSpy = vi.spyOn(portalStatus, "getFormatGroup");
    const statusSpy = vi.spyOn(portalStatus, "resolveDocumentPortalStatus");

    // 25 documents (> 10 pageSize) so we can distinguish full-list filter passes from page-row rendering
    const docs: IndexDocumentEntry[] = Array.from({ length: 25 }, (_, i) => ({
      doc_key: `key-${i}`,
      doc_id: `doc-${String(i).padStart(2, "0")}.md`,
      state: "ACTIVE",
      active_version: 1,
      latest_version: 1,
      updated_at: "2026-01-10T08:30:00Z",
    }));

    const { rerender } = render(
      <DocumentListView {...baseProps} documents={docs} reconciling={false} />
    );

    // With default "all" filters, getFormatGroup & resolveDocumentPortalStatus are only called
    // for the 10 visible pageDocs (not all 25 documents)
    expect(formatSpy.mock.calls.length).toBeLessThanOrEqual(10);
    expect(statusSpy.mock.calls.length).toBeLessThanOrEqual(10);

    // Apply search filter -> triggers 1 filter pass over 25 docs, still skipping format/status helpers
    formatSpy.mockClear();
    statusSpy.mockClear();
    const filterSpy = vi.spyOn(docs, "filter");

    fireEvent.change(screen.getByLabelText("Tìm kiếm tài liệu theo tên"), {
      target: { value: "doc-0" },
    });

    expect(filterSpy).toHaveBeenCalledTimes(1);
    // Only matching pageDocs (doc-00..doc-09 = 10 rows) call format/status during row render;
    // the 25-doc filter pass itself made 0 format/status calls.
    expect(formatSpy.mock.calls.length).toBe(10);
    expect(statusSpy.mock.calls.length).toBe(10);

    // Unrelated parent re-render (reconciling flips) -> filteredDocs useMemo skips docs.filter completely
    filterSpy.mockClear();
    rerender(
      <DocumentListView {...baseProps} documents={docs} reconciling={true} />
    );
    expect(filterSpy).not.toHaveBeenCalled();

    formatSpy.mockRestore();
    statusSpy.mockRestore();
    filterSpy.mockRestore();
  });
});
