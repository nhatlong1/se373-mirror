"use client";
import { Ban, ExternalLink, Eye, FolderInput, MoreHorizontal, Pencil, Plus, RefreshCw, Search, Square, Trash2, Upload } from "lucide-react";

import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import {
  DocumentError,
  IndexDocumentEntry,
  OperationEvent,
} from "@/types/portal";
import { Badge } from "@/components/ui/Badge";
import { Button, buttonClasses } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { SkeletonLine } from "@/components/ui/Skeleton";
import { getDocumentIndexStatusLabel } from "@/config/portalLabels";
import {
  formatChunkProgress,
  formatOperationErrorCode,
  formatOperationStep,
  formatPortalStageLabel,
  getFormatGroup,
  getOperationProgressPercent,
  isActiveOperationStatus,
  isEditableTextDoc,
  resolveDocumentPortalStatus,
} from "@/components/portal/portalStatus";

interface DocumentListViewProps {
  documents: IndexDocumentEntry[];
  latestOpsByDocId?: Record<string, OperationEvent>;
  lastErrorsByDocId?: Record<string, DocumentError>;
  deletingDocIds?: Record<string, boolean>;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
  onOpenUpload: () => void;
  onOpenDirectoryIngest: () => void;
  onReconcile: () => void;
  reconciling: boolean;
  onSelectDoc: (docId: string) => void;
  onEditDoc?: (docId: string) => void;
  onUploadNewVersion: (docId: string) => void;
  onReindexDoc: (docId: string) => void;
  onRetractDoc: (docId: string) => void;
  onDeleteDoc: (docId: string, state?: string) => void;
  onCancelOperation: (opId: string) => void;
  onVisibleErroredDocIdsChange?: (docIds: string[]) => void;
}

const CARD =
  "rounded-xl border border-edgeHair bg-surface [contain:layout_paint]";

/** Pane input/select: opaque surface, hairline edge, pine focus ring. */
const PANE_FIELD =
  "cursor-pointer rounded-lg border border-edgeControl bg-surface px-3 py-2 text-xs text-ink placeholder:text-ink-mute motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 hover:border-edgeStrong focus-visible:border-accent bizcare-focus";

export interface DocumentRowAction {
  key: string;
  label: string;
  icon: React.ReactNode;
  disabled?: boolean;
  onSelect: () => void;
}

/**
 * Row action menu: a quiet `⋯` trigger that opens a crisp popover of the
 * per-row actions. Closes on outside click, Escape and after a pick. Rows near
 * the bottom of the table open it upward so the table's overflow never clips it.
 */
function DocumentRowActionsMenu({
  documentName,
  actions,
  openUp = false,
}: {
  documentName: string;
  actions: DocumentRowAction[];
  openUp?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const menuId = useId();
  const menuLabel = `Thao tác cho ${documentName}`;

  const openMenuAt = (index: number) => {
    if (actions.length === 0) return;
    const clamped = Math.max(0, Math.min(index, actions.length - 1));
    setActiveIndex(clamped);
    setOpen(true);
  };

  useEffect(() => {
    if (!open) return;
    itemRefs.current = itemRefs.current.slice(0, actions.length);
    itemRefs.current[activeIndex]?.focus();
  }, [open, activeIndex, actions.length]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const handleTriggerKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      openMenuAt(0);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      openMenuAt(actions.length - 1);
    }
  };

  const handleMenuKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (actions.length === 0) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveIndex((prev) => (prev + 1) % actions.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIndex((prev) => (prev - 1 + actions.length) % actions.length);
    } else if (e.key === "Home") {
      e.preventDefault();
      setActiveIndex(0);
    } else if (e.key === "End") {
      e.preventDefault();
      setActiveIndex(actions.length - 1);
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      setOpen(false);
      triggerRef.current?.focus();
    } else if (e.key === "Tab") {
      setOpen(false);
    }
  };

  return (
    <div ref={rootRef} className="relative inline-block text-left">
      <button
        ref={triggerRef}
        type="button"
        aria-label={menuLabel}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => {
          if (open) {
            setOpen(false);
          } else {
            openMenuAt(0);
          }
        }}
        onKeyDown={handleTriggerKeyDown}
        className="cursor-pointer rounded-lg border border-transparent p-1.5 text-ink-soft motion-safe:transition-colors motion-safe:duration-150 hover:border-edgeHair hover:bg-surface-subtle hover:text-ink bizcare-focus"
      >
        <MoreHorizontal className="h-4 w-4" aria-hidden="true" />
      </button>

      {open && (
        <div
          id={menuId}
          role="menu"
          aria-label={menuLabel}
          onKeyDown={handleMenuKeyDown}
          className={`absolute right-0 z-30 min-w-[192px] rounded-lg border border-edgeHair bg-surface py-1 shadow-popover ${
            openUp ? "bottom-full mb-1" : "top-full mt-1"
          }`}
        >
          {actions.map((action, i) => (
            <React.Fragment key={action.key}>
              {i === 1 && (
                <div role="separator" className="my-1 border-t border-edgeHair" />
              )}
              <button
                ref={(node) => {
                  itemRefs.current[i] = node;
                }}
                type="button"
                role="menuitem"
                disabled={action.disabled}
                tabIndex={i === activeIndex ? 0 : -1}
                onClick={() => {
                  if (action.disabled) return;
                  setOpen(false);
                  action.onSelect();
                }}
                className="flex w-full cursor-pointer items-center gap-2 px-3 py-1.5 text-left text-xs text-ink-soft motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle hover:text-ink bizcare-focus-inset focus-visible:bg-surface-subtle focus-visible:text-ink disabled:cursor-not-allowed disabled:opacity-40"
              >
                <span aria-hidden="true" className="shrink-0 text-ink-mute">
                  {action.icon}
                </span>
                {action.label}
              </button>
            </React.Fragment>
          ))}
        </div>
      )}
    </div>
  );
}

function ToolbarOverflowMenu({
  onReconcile,
  disabled,
  reconciling,
}: {
  onReconcile: () => void;
  disabled: boolean;
  reconciling: boolean;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const itemRef = useRef<HTMLButtonElement>(null);
  const menuId = useId();

  useEffect(() => {
    if (!open) return;
    itemRef.current?.focus();
    const onPointerDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  return (
    <div ref={rootRef} className="relative inline-block text-left">
      <button
        ref={triggerRef}
        type="button"
        aria-label="Thao tác khác"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen((v) => !v)}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault();
            setOpen(true);
          }
        }}
        className={buttonClasses({ variant: "outline", size: "sm" })}
      >
        <MoreHorizontal className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
      </button>

      {open && (
        <div
          id={menuId}
          role="menu"
          aria-label="Thao tác khác"
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              e.preventDefault();
              e.stopPropagation();
              setOpen(false);
              triggerRef.current?.focus();
            } else if (e.key === "Tab") {
              setOpen(false);
            }
          }}
          className="absolute right-0 top-full z-30 mt-1 min-w-[180px] rounded-lg border border-edgeHair bg-surface py-1 shadow-popover"
        >
          <button
            ref={itemRef}
            type="button"
            role="menuitem"
            disabled={disabled}
            onClick={() => {
              setOpen(false);
              onReconcile();
            }}
            className="flex w-full cursor-pointer items-center gap-2 px-3 py-1.5 text-left text-xs text-ink-soft motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle hover:text-ink bizcare-focus-inset focus-visible:bg-surface-subtle focus-visible:text-ink disabled:cursor-not-allowed disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 shrink-0 text-ink-mute ${reconciling ? "animate-spin" : ""}`}
              strokeWidth={2}
              aria-hidden="true"
            />
            {reconciling ? "Đang đồng bộ..." : "Đồng bộ lại"}
          </button>
        </div>
      )}
    </div>
  );
}

export function resolvePortalIndexStatus(
  doc: IndexDocumentEntry,
  latestOp?: OperationEvent | null,
  fallbackError?: DocumentError | null
): string {
  return resolveDocumentPortalStatus(doc, latestOp, fallbackError).status;
}

export function DocumentListView({
  documents,
  latestOpsByDocId,
  lastErrorsByDocId,
  deletingDocIds,
  loading,
  error,
  onRefresh,
  onOpenUpload,
  onOpenDirectoryIngest,
  onReconcile,
  reconciling,
  onSelectDoc,
  onEditDoc,
  onUploadNewVersion,
  onReindexDoc,
  onRetractDoc,
  onDeleteDoc,
  onCancelOperation,
  onVisibleErroredDocIdsChange,
}: DocumentListViewProps) {
  const [searchTerm, setSearchTerm] = useState("");
  const [formatFilter, setFormatFilter] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

  const filteredDocs = useMemo(() => {
    const normalizedSearch = searchTerm.trim().toLowerCase();
    const filterBySearch = normalizedSearch.length > 0;
    const filterByFormat = formatFilter !== "all";
    const filterByStatus = statusFilter !== "all";

    if (!filterBySearch && !filterByFormat && !filterByStatus) {
      return documents;
    }

    return documents.filter((doc) => {
      // Search filter without regex
      if (filterBySearch && !doc.doc_id.toLowerCase().includes(normalizedSearch)) {
        return false;
      }

      // Format filter
      if (filterByFormat) {
        const fmt = getFormatGroup(doc.doc_id);
        if (fmt.group !== formatFilter) {
          return false;
        }
      }

      // Status filter using unified runtime resolution
      if (filterByStatus) {
        const resolved = resolveDocumentPortalStatus(
          doc,
          latestOpsByDocId?.[doc.doc_id],
          lastErrorsByDocId?.[doc.doc_id]
        );
        if (resolved.status !== statusFilter) {
          return false;
        }
      }

      return true;
    });
  }, [documents, searchTerm, formatFilter, statusFilter, latestOpsByDocId, lastErrorsByDocId]);

  const totalPages = Math.max(1, Math.ceil(filteredDocs.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const startIndex = (safePage - 1) * pageSize;
  const pageDocs = filteredDocs.slice(startIndex, startIndex + pageSize);

  const visibleMissingErrorKey = pageDocs
    .filter(
      (doc) =>
        doc.has_error === true &&
        (doc.state || "").toUpperCase() === "STORED" &&
        !lastErrorsByDocId?.[doc.doc_id]
    )
    .map((doc) => doc.doc_id)
    .join("\0");

  useEffect(() => {
    if (!onVisibleErroredDocIdsChange || !visibleMissingErrorKey) return;
    onVisibleErroredDocIdsChange(visibleMissingErrorKey.split("\0"));
  }, [onVisibleErroredDocIdsChange, visibleMissingErrorKey]);

  return (
    <div className="space-y-4">
      {/* Control bar */}
      <div className={`${CARD} flex flex-col items-stretch justify-between gap-3 p-4 sm:flex-row sm:items-center`}>
        <div className="flex flex-1 flex-wrap items-center gap-2">
          <div className="relative min-w-[180px] flex-1">
            <input
              type="text"
              value={searchTerm}
              onChange={(e) => {
                setSearchTerm(e.target.value);
                setPage(1);
              }}
              placeholder="Tìm kiếm tài liệu theo tên..."
              aria-label="Tìm kiếm tài liệu theo tên"
              className={`${PANE_FIELD} w-full cursor-text pl-8 pr-3`}
            />
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-mute" strokeWidth={2} aria-hidden="true" />
          </div>
          <select
            value={formatFilter}
            onChange={(e) => {
              setFormatFilter(e.target.value);
              setPage(1);
            }}
            aria-label="Lọc theo định dạng tài liệu"
            className={PANE_FIELD}
          >
            <option value="all">Tất cả định dạng</option>
            <option value="plaintext">Văn bản thuần (.txt, .md, .markdown, .html)</option>
            <option value="pdf">PDF (.pdf)</option>
            <option value="table">Bảng (.csv, .xlsx)</option>
          </select>
          <select
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setPage(1);
            }}
            aria-label="Lọc theo trạng thái tài liệu"
            className={PANE_FIELD}
          >
            <option value="all">Tất cả trạng thái</option>
            <option value="indexed">{getDocumentIndexStatusLabel("indexed")}</option>
            <option value="indexing">{getDocumentIndexStatusLabel("indexing")}</option>
            <option value="pending">{getDocumentIndexStatusLabel("pending")}</option>
            <option value="failed">{getDocumentIndexStatusLabel("failed")}</option>
            <option value="retracted">{getDocumentIndexStatusLabel("retracted")}</option>
            <option value="deleted">{getDocumentIndexStatusLabel("deleted")}</option>
          </select>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" onClick={onOpenDirectoryIngest} disabled={loading || reconciling}>
            <span className="inline-flex items-center gap-1.5">
              <FolderInput className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
              Tải thư mục
            </span>
          </Button>
          <Button variant="outline" size="sm" onClick={onRefresh} disabled={loading}>
            {loading ? (
              "Đang tải..."
            ) : (
              <span className="inline-flex items-center gap-1.5">
                <RefreshCw className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
                Làm mới
              </span>
            )}
          </Button>
          <Button size="sm" onClick={onOpenUpload}>
            <span className="inline-flex items-center gap-1.5">
              <Plus className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
              Tải tài liệu
            </span>
          </Button>
          <ToolbarOverflowMenu
            onReconcile={onReconcile}
            disabled={loading || reconciling}
            reconciling={reconciling}
          />
        </div>
      </div>

      {/* Error Banner */}
      {error && (
        <div className="flex items-center justify-between rounded-xl border border-status-urgent/25 bg-status-urgent/[0.06] p-4 text-xs text-status-urgent">
          <div>
            <span className="font-semibold">Lỗi tải dữ liệu:</span> {error}
          </div>
          <button
            type="button"
            onClick={onRefresh}
            className="ml-4 cursor-pointer rounded font-semibold underline underline-offset-2 motion-safe:transition-opacity motion-safe:duration-150 hover:opacity-80 bizcare-focus"
          >
            Thử lại
          </button>
        </div>
      )}

      {/* Document Table */}
      <div className={`${CARD} overflow-hidden`}>
        {loading && documents.length === 0 ? (
          <div className="space-y-4 p-5" aria-busy="true" aria-label="Đang tải danh sách tri thức...">
            <SkeletonLine className="h-4 w-1/3" />
            {[0, 1, 2, 3, 4].map((i) => (
              <div key={i} className="grid grid-cols-1 gap-3 sm:grid-cols-4">
                <SkeletonLine className="w-full" />
                <SkeletonLine className="w-2/3" />
                <SkeletonLine className="w-1/2" />
                <SkeletonLine className="w-3/4" />
              </div>
            ))}
          </div>
        ) : filteredDocs.length === 0 ? (
          <EmptyState
            title={
              documents.length === 0
                ? "Chưa có tài liệu tri thức nào trong Workspace này"
                : "Không tìm thấy tài liệu phù hợp với bộ lọc"
            }
            hint={
              documents.length === 0
                ? "Tải lên tài liệu chính sách, FAQ, thực đơn hoặc bảng giá để AI Agent có thể tra cứu và giải đáp tự động cho khách hàng."
                : "Hãy thử thay đổi từ khóa tìm kiếm hoặc bỏ chọn các bộ lọc trạng thái."
            }
            action={
              documents.length === 0 ? (
                <Button size="sm" onClick={onOpenUpload}>
                  <span className="inline-flex items-center gap-1.5">
                    <Plus className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
                    Tải tài liệu đầu tiên
                  </span>
                </Button>
              ) : undefined
            }
          />
        ) : (
          <>
            <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <caption className="sr-only">Danh sách tài liệu tri thức</caption>
              <thead className="border-b border-edgeHair bg-surface-subtle text-[10px] font-semibold uppercase tracking-wider text-ink-soft">
                <tr>
                  <th scope="col" className="py-3 px-4">Mã tài liệu / Đường dẫn</th>
                  <th scope="col" className="py-3 px-3">Nhóm định dạng</th>
                  <th scope="col" className="py-3 px-3">Phiên bản</th>
                  <th scope="col" className="py-3 px-3">Trạng thái Index</th>
                  <th scope="col" className="py-3 px-3">Cập nhật lần cuối</th>
                  <th scope="col" className="py-3 px-4 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-edgeHair">
                {pageDocs.map((doc, index) => {
                  const fmt = getFormatGroup(doc.doc_id);
                  const isDeleted = (doc.state || "").toUpperCase() === "DELETED";
                  const isDeleting = Boolean(deletingDocIds?.[doc.doc_id]);
                  const resolved = resolveDocumentPortalStatus(
                    doc,
                    latestOpsByDocId?.[doc.doc_id],
                    lastErrorsByDocId?.[doc.doc_id]
                  );
                  const activeOp = latestOpsByDocId?.[doc.doc_id];
                  const canCancel = Boolean(activeOp && isActiveOperationStatus(activeOp.status));
                  const stageText = formatPortalStageLabel(resolved.stage);
                  const stepText = formatOperationStep(
                    resolved.stageIndex,
                    resolved.stageCount
                  );
                  const chunkText = formatChunkProgress(resolved.progress);
                  const progressPercent = getOperationProgressPercent(
                    resolved.stageIndex,
                    resolved.stageCount,
                    resolved.progress
                  );
                  const errorCodeLabel = formatOperationErrorCode(resolved.errorCode);
                  const indexingDetail = [stepText, stageText]
                    .filter(Boolean)
                    .join(" · ");

                  return (
                    <tr
                      key={doc.doc_id}
                      className="motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle/60"
                    >
                      <td className="py-3 px-4">
                        <button
                          type="button"
                          onClick={() => onSelectDoc(doc.doc_id)}
                          className="block max-w-xs cursor-pointer truncate rounded text-left font-medium text-accent-ink hover:underline bizcare-focus sm:max-w-md"
                        >
                          {doc.doc_id}
                        </button>
                        {doc.source_url && (
                          <a
                            href={doc.source_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            title={doc.source_url}
                            className="mt-0.5 inline-flex max-w-xs items-center gap-1 truncate text-[10.5px] text-ink-mute hover:text-accent-ink hover:underline sm:max-w-md"
                          >
                            <ExternalLink className="h-2.5 w-2.5 shrink-0" strokeWidth={2} aria-hidden="true" />
                            <span className="truncate">{doc.source_url}</span>
                          </a>
                        )}
                      </td>
                      <td className="py-3 px-3">
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                            fmt.group === "plaintext"
                              ? "border-status-info/30 bg-status-info/10 text-status-info"
                              : fmt.group === "pdf"
                              ? "border-status-urgent/30 bg-status-urgent/10 text-status-urgent"
                              : fmt.group === "table"
                              ? "border-accent/30 bg-accent-soft text-accent-ink"
                              : "border-edgeHair bg-surface-subtle text-ink-soft"
                          }`}
                        >
                          {fmt.label}
                        </span>
                      </td>
                      <td className="py-3 px-3">
                        {doc.active_version > 0 ? (
                          <>
                            <span className="font-semibold text-ink">
                              v{doc.active_version}
                            </span>
                            {doc.latest_version > doc.active_version && (
                              <span className="ml-1 text-[10px] text-ink-mute">
                                (mới: v{doc.latest_version})
                              </span>
                            )}
                          </>
                        ) : (
                          <span className="text-ink-soft">
                            Chưa áp dụng
                            {doc.latest_version > 0 && (
                              <span className="ml-1 text-[10px] text-ink-mute">
                                (v{doc.latest_version})
                              </span>
                            )}
                          </span>
                        )}
                      </td>
                      <td className="py-3 px-3">
                        {isDeleting ? (
                          <Badge variant="danger" pulseDot>
                            Đang xóa...
                          </Badge>
                        ) : resolved.status === "indexed" ? (
                          <Badge variant="success">
                            {getDocumentIndexStatusLabel("indexed")} (v{doc.active_version})
                          </Badge>
                        ) : resolved.status === "indexing" ? (
                          <div className="space-y-1">
                            <Badge variant="warning" pulseDot>
                              {getDocumentIndexStatusLabel("indexing")}{indexingDetail ? ` (${indexingDetail})` : "..."}
                            </Badge>
                            {(chunkText || progressPercent !== null) && (
                              <div className="flex items-center gap-2">
                                {progressPercent !== null && (
                                  <div
                                    role="progressbar"
                                    aria-label={`Tiến độ index ${doc.doc_id}`}
                                    aria-valuemin={0}
                                    aria-valuemax={100}
                                    aria-valuenow={progressPercent}
                                    className="h-1.5 w-24 overflow-hidden rounded-full bg-surface-subtle"
                                  >
                                    <div
                                      className="h-full rounded-full bg-status-high motion-safe:transition-[width] motion-safe:duration-200"
                                      style={{ width: `${progressPercent}%` }}
                                    />
                                  </div>
                                )}
                                <span className="text-[10px] tabular-nums text-ink-soft">
                                  {chunkText ?? `${progressPercent}%`}
                                </span>
                              </div>
                            )}
                          </div>
                        ) : resolved.status === "failed" ? (
                          <div className="inline-flex flex-wrap items-center gap-1.5">
                            <Badge variant="danger">{getDocumentIndexStatusLabel("failed")}</Badge>
                            {resolved.errorCode && (
                              <span
                                title={errorCodeLabel ?? resolved.errorCode}
                                className="rounded border border-status-urgent/25 bg-status-urgent/[0.08] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-status-urgent"
                              >
                                {resolved.errorCode}
                              </span>
                            )}
                            {resolved.errorReason && (
                              <span
                                title={
                                  resolved.errorCode
                                    ? `[${resolved.errorCode}] ${resolved.errorReason}`
                                    : resolved.errorReason
                                }
                                className="max-w-[180px] truncate text-[10px] text-status-urgent"
                              >
                                ({resolved.errorReason})
                              </span>
                            )}
                          </div>
                        ) : resolved.status === "pending" ? (
                          <Badge variant="warning">
                            {getDocumentIndexStatusLabel("pending")}{indexingDetail ? ` (${indexingDetail})` : ""}
                          </Badge>
                        ) : resolved.status === "retracted" ? (
                          <Badge variant="warning">{getDocumentIndexStatusLabel("retracted")}</Badge>
                        ) : resolved.status === "deleted" ? (
                          <Badge variant="info">{getDocumentIndexStatusLabel("deleted")}</Badge>
                        ) : (
                          <Badge variant="info">{getDocumentIndexStatusLabel(resolved.status)}</Badge>
                        )}
                      </td>
                      <td className="py-3 px-3 text-ink-soft tabular-nums">
                        {new Date(doc.updated_at).toLocaleString("vi-VN", {
                          dateStyle: "short",
                          timeStyle: "short",
                        })}
                      </td>
                      <td className="py-2 px-4 text-right">
                        <DocumentRowActionsMenu
                          documentName={doc.doc_id}
                          openUp={pageDocs.length > 2 && index >= pageDocs.length - 2}
                          actions={[
                            ...(canCancel
                              ? [
                                  {
                                    key: "cancel",
                                    label: "Hủy tác vụ đang chạy",
                                    icon: (
                                      <Square className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
                                    ),
                                    onSelect: () => onCancelOperation(activeOp!.op_id),
                                  },
                                ]
                              : []),
                            {
                              key: "detail",
                              label: "Xem chi tiết",
                              icon: (
                                <Eye className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
                              ),
                              onSelect: () => onSelectDoc(doc.doc_id),
                            },
                            ...(onEditDoc && !isDeleted && isEditableTextDoc(doc.doc_id)
                              ? [
                                  {
                                    key: "edit",
                                    label: "Chỉnh sửa nội dung",
                                    icon: (
                                      <Pencil className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
                                    ),
                                    onSelect: () => onEditDoc(doc.doc_id),
                                  },
                                ]
                              : []),
                            ...(!isDeleted
                              ? [
                                  {
                                    key: "upload-version",
                                    label: "Tải phiên bản mới",
                                    icon: (
                                      <Upload className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
                                    ),
                                    onSelect: () => onUploadNewVersion(doc.doc_id),
                                  },
                                ]
                              : []),
                            ...(!isDeleted
                              ? [
                                  {
                                    key: "reindex",
                                    label: "Index lại",
                                    icon: (
                                      <RefreshCw className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
                                    ),
                                    onSelect: () => onReindexDoc(doc.doc_id),
                                  },
                                ]
                              : []),
                            ...(!isDeleted
                              ? [
                                  {
                                    key: "retract",
                                    label: "Thu hồi khỏi tìm kiếm",
                                    icon: (
                                      <Ban className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
                                    ),
                                    onSelect: () => onRetractDoc(doc.doc_id),
                                  },
                                ]
                              : []),
                            ...(!isDeleted
                              ? [
                                  {
                                    key: "delete",
                                    label: isDeleting ? "Đang xóa..." : "Xóa tài liệu",
                                    icon: (
                                      <Trash2 className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
                                    ),
                                    disabled: isDeleting,
                                    onSelect: () => onDeleteDoc(doc.doc_id, doc.state),
                                  },
                                ]
                              : []),
                          ]}
                        />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-edgeHair bg-surface px-4 py-3 text-xs text-ink-soft">
              <div>
                Hiển thị{" "}
                <span className="font-semibold text-ink">
                  {filteredDocs.length === 0 ? 0 : startIndex + 1}–
                  {Math.min(startIndex + pageSize, filteredDocs.length)}
                </span>{" "}
                / {filteredDocs.length} tài liệu
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <label className="inline-flex items-center gap-1.5">
                  <span>Số dòng</span>
                  <select
                    value={pageSize}
                    onChange={(e) => {
                      setPageSize(Number(e.target.value));
                      setPage(1);
                    }}
                    className={PANE_FIELD}
                  >
                    {[10, 25, 50, 100].map((n) => (
                      <option key={n} value={n}>
                        {n}
                      </option>
                    ))}
                  </select>
                </label>

                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setPage(1)}
                  disabled={safePage <= 1}
                  aria-label="Trang đầu"
                >
                  «
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setPage(Math.max(1, safePage - 1))}
                  disabled={safePage <= 1}
                  aria-label="Trang trước"
                >
                  ‹
                </Button>

                <label className="inline-flex items-center gap-1.5">
                  <span>Trang</span>
                  <select
                    value={safePage}
                    onChange={(e) => setPage(Number(e.target.value))}
                    className={PANE_FIELD}
                    aria-label="Chọn trang"
                  >
                    {Array.from({ length: totalPages }, (_, i) => i + 1).map((n) => (
                      <option key={n} value={n}>
                        {n}
                      </option>
                    ))}
                  </select>
                  <span>/ {totalPages}</span>
                </label>

                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setPage(Math.min(totalPages, safePage + 1))}
                  disabled={safePage >= totalPages}
                  aria-label="Trang sau"
                >
                  ›
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setPage(totalPages)}
                  disabled={safePage >= totalPages}
                  aria-label="Trang cuối"
                >
                  »
                </Button>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
