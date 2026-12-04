"use client";

import React, { useState } from "react";
import {
  DocumentError,
  IndexDocumentEntry,
  OperationEvent,
} from "@/types/portal";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { SkeletonLine } from "@/components/ui/Skeleton";
import {
  formatPortalStageLabel,
  getFormatGroup,
  resolveDocumentPortalStatus,
} from "@/components/portal/portalStatus";

interface DocumentListViewProps {
  documents: IndexDocumentEntry[];
  latestOpsByDocId?: Record<string, OperationEvent>;
  lastErrorsByDocId?: Record<string, DocumentError>;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
  onOpenUpload: () => void;
  onSelectDoc: (docId: string) => void;
  onEditDoc: (docId: string, version: number, latestVersion: number) => void;
  onReindexDoc: (docId: string) => void;
}

const CARD =
  "rounded-2xl border border-slate-900/[0.08] bg-white/80 shadow-glass backdrop-blur-md dark:border-white/[0.08] dark:bg-ink-900/85";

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
  loading,
  error,
  onRefresh,
  onOpenUpload,
  onSelectDoc,
  onEditDoc,
  onReindexDoc,
}: DocumentListViewProps) {
  const [searchTerm, setSearchTerm] = useState("");
  const [formatFilter, setFormatFilter] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<string>("all");

  const filteredDocs = documents.filter((doc) => {
    // Search filter without regex
    if (searchTerm.trim().length > 0) {
      const q = searchTerm.trim().toLowerCase();
      if (!doc.doc_id.toLowerCase().includes(q)) {
        return false;
      }
    }

    // Format filter
    const fmt = getFormatGroup(doc.doc_id);
    if (formatFilter !== "all" && fmt.group !== formatFilter) {
      return false;
    }

    // Status filter using unified S4 runtime resolution
    const resolved = resolveDocumentPortalStatus(
      doc,
      latestOpsByDocId?.[doc.doc_id],
      lastErrorsByDocId?.[doc.doc_id]
    );
    if (statusFilter !== "all" && resolved.status !== statusFilter) {
      return false;
    }

    return true;
  });

  return (
    <div className="space-y-4">
      {/* Control bar */}
      <div className={`${CARD} flex flex-col items-stretch justify-between gap-3 p-4 sm:flex-row sm:items-center`}>
        <div className="flex flex-1 flex-wrap items-center gap-2">
          <div className="relative min-w-[180px] flex-1">
            <input
              type="text"
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              placeholder="Tìm kiếm tài liệu theo tên..."
              className="w-full rounded-xl border border-slate-200 bg-white/90 py-2 pl-8 pr-3 text-xs text-slate-900 placeholder:text-slate-400 motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:border-white/10 dark:bg-ink-850/90 dark:text-slate-100"
            />
            <svg
              aria-hidden="true"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth={2}
              className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
            >
              <path strokeLinecap="round" strokeLinejoin="round" d="M21 21l-4.35-4.35m1.6-5.4a7 7 0 11-14 0 7 7 0 0114 0z" />
            </svg>
          </div>
          <select
            value={formatFilter}
            onChange={(e) => setFormatFilter(e.target.value)}
            className="cursor-pointer rounded-xl border border-slate-200 bg-white/90 px-3 py-2 text-xs text-slate-700 motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:border-white/10 dark:bg-ink-850/90 dark:text-slate-300"
          >
            <option value="all">Tất cả định dạng</option>
            <option value="plaintext">Plaintext (.txt, .md, .markdown, .html)</option>
            <option value="pdf">PDF (.pdf)</option>
            <option value="table">Bảng (.csv, .xlsx)</option>
          </select>
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="cursor-pointer rounded-xl border border-slate-200 bg-white/90 px-3 py-2 text-xs text-slate-700 motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:border-white/10 dark:bg-ink-850/90 dark:text-slate-300"
          >
            <option value="all">Tất cả trạng thái</option>
            <option value="indexed">Đã index (indexed)</option>
            <option value="indexing">Đang xử lý (indexing)</option>
            <option value="pending">Chờ xử lý (pending)</option>
            <option value="failed">Lỗi (failed)</option>
            <option value="retracted">Đã thu hồi (retracted)</option>
            <option value="deleted">Đã xóa (deleted)</option>
          </select>
        </div>

        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={onRefresh} disabled={loading}>
            {loading ? (
              "Đang tải..."
            ) : (
              <span className="inline-flex items-center gap-1.5">
                <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className="h-3.5 w-3.5">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M4.5 12a7.5 7.5 0 0113.15-4.9L20 9.5m0-5v5h-5m4.5 2.5a7.5 7.5 0 01-13.15 4.9L4 14.5m0 5v-5h5" />
                </svg>
                Làm mới
              </span>
            )}
          </Button>
          <Button size="sm" onClick={onOpenUpload}>
            <span className="inline-flex items-center gap-1.5">
              <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className="h-3.5 w-3.5">
                <path strokeLinecap="round" strokeLinejoin="round" d="M12 4.5v15m7.5-7.5h-15" />
              </svg>
              Tải tài liệu
            </span>
          </Button>
        </div>
      </div>

      {/* Error Banner */}
      {error && (
        <div className="flex items-center justify-between rounded-2xl border border-rose-500/25 bg-rose-500/10 p-4 text-xs text-rose-700 dark:text-rose-300">
          <div>
            <span className="font-semibold">Lỗi tải dữ liệu:</span> {error}
          </div>
          <button
            type="button"
            onClick={onRefresh}
            className="ml-4 cursor-pointer rounded-md font-semibold underline underline-offset-2 motion-safe:transition-opacity motion-safe:duration-150 hover:opacity-80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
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
                    <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className="h-3.5 w-3.5">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M12 4.5v15m7.5-7.5h-15" />
                    </svg>
                    Tải tài liệu đầu tiên
                  </span>
                </Button>
              ) : undefined
            }
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-900/[0.08] bg-slate-900/[0.03] text-[10px] font-semibold uppercase tracking-wider text-slate-600 dark:border-white/[0.08] dark:bg-white/[0.04] dark:text-slate-400">
                <tr>
                  <th className="py-3 px-4">Mã tài liệu / Đường dẫn</th>
                  <th className="py-3 px-3">Nhóm định dạng</th>
                  <th className="py-3 px-3">Phiên bản</th>
                  <th className="py-3 px-3">Trạng thái Index (S4)</th>
                  <th className="py-3 px-3">Cập nhật lần cuối</th>
                  <th className="py-3 px-4 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-900/[0.06] dark:divide-white/[0.06]">
                {filteredDocs.map((doc) => {
                  const fmt = getFormatGroup(doc.doc_id);
                  const isPlaintext = fmt.group === "plaintext";
                  const isDeleted = (doc.state || "").toUpperCase() === "DELETED";
                  const resolved = resolveDocumentPortalStatus(
                    doc,
                    latestOpsByDocId?.[doc.doc_id],
                    lastErrorsByDocId?.[doc.doc_id]
                  );
                  const targetVer = doc.active_version || doc.latest_version || 1;
                  const latestVer = doc.latest_version || targetVer;
                  const stageText = formatPortalStageLabel(resolved.stage);

                  return (
                    <tr
                      key={doc.doc_id}
                      className="motion-safe:transition-colors motion-safe:duration-150 hover:bg-slate-900/[0.03] dark:hover:bg-white/[0.04]"
                    >
                      <td className="py-3 px-4">
                        <button
                          type="button"
                          onClick={() => onSelectDoc(doc.doc_id)}
                          className="block max-w-xs cursor-pointer truncate text-left font-medium text-indigo-600 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:text-indigo-400 sm:max-w-md"
                        >
                          {doc.doc_id}
                        </button>
                      </td>
                      <td className="py-3 px-3">
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                            fmt.group === "plaintext"
                              ? "border-violet-500/20 bg-violet-500/10 text-violet-700 dark:text-violet-300"
                              : fmt.group === "pdf"
                              ? "border-rose-500/20 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                              : fmt.group === "table"
                              ? "border-emerald-500/20 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                              : "border-slate-900/[0.08] bg-slate-900/[0.04] text-slate-700 dark:border-white/10 dark:bg-white/[0.06] dark:text-slate-300"
                          }`}
                        >
                          {fmt.label}
                        </span>
                      </td>
                      <td className="py-3 px-3">
                        {doc.active_version > 0 ? (
                          <>
                            <span className="font-semibold text-slate-700 dark:text-slate-300">
                              v{doc.active_version}
                            </span>
                            {doc.latest_version > doc.active_version && (
                              <span className="ml-1 text-[10px] text-slate-500 dark:text-slate-400">
                                (mới: v{doc.latest_version})
                              </span>
                            )}
                          </>
                        ) : (
                          <span className="text-slate-600 dark:text-slate-400">
                            Chưa active
                            {doc.latest_version > 0 && (
                              <span className="ml-1 text-[10px] text-slate-500 dark:text-slate-400">
                                (v{doc.latest_version})
                              </span>
                            )}
                          </span>
                        )}
                      </td>
                      <td className="py-3 px-3">
                        {resolved.status === "indexed" ? (
                          <Badge variant="success">
                            Đã index (v{doc.active_version})
                          </Badge>
                        ) : resolved.status === "indexing" ? (
                          <Badge variant="warning" pulseDot>
                            Đang index{stageText ? ` (${stageText})` : "..."}
                          </Badge>
                        ) : resolved.status === "failed" ? (
                          <div className="inline-flex flex-wrap items-center gap-1.5">
                            <Badge variant="danger">Lỗi index</Badge>
                            {resolved.errorReason && (
                              <span
                                title={resolved.errorReason}
                                className="max-w-[180px] truncate text-[10px] text-rose-600 dark:text-rose-400"
                              >
                                ({resolved.errorReason})
                              </span>
                            )}
                          </div>
                        ) : resolved.status === "pending" ? (
                          <Badge variant="warning">Chờ index (pending)</Badge>
                        ) : resolved.status === "retracted" ? (
                          <Badge variant="warning">Đã thu hồi</Badge>
                        ) : resolved.status === "deleted" ? (
                          <Badge variant="info">Đã xóa</Badge>
                        ) : (
                          <Badge variant="info">{resolved.status}</Badge>
                        )}
                      </td>
                      <td className="py-3 px-3 text-slate-600 dark:text-slate-400">
                        {new Date(doc.updated_at).toLocaleString("vi-VN", {
                          dateStyle: "short",
                          timeStyle: "short",
                        })}
                      </td>
                      <td className="space-x-2 py-3 px-4 text-right">
                        <button
                          type="button"
                          onClick={() => onSelectDoc(doc.doc_id)}
                          className="cursor-pointer text-xs font-semibold text-slate-600 motion-safe:transition-colors motion-safe:duration-150 hover:text-indigo-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:text-slate-300 dark:hover:text-indigo-400"
                        >
                          Chi tiết
                        </button>
                        {isPlaintext && !isDeleted && (
                          <button
                            type="button"
                            onClick={() => onEditDoc(doc.doc_id, targetVer, latestVer)}
                            className="cursor-pointer text-xs font-semibold text-indigo-600 motion-safe:transition-colors motion-safe:duration-150 hover:text-indigo-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:text-indigo-400 dark:hover:text-indigo-300"
                          >
                            Sửa FAQ
                          </button>
                        )}
                        {!isDeleted && (
                          <button
                            type="button"
                            onClick={() => onReindexDoc(doc.doc_id)}
                            className="cursor-pointer text-xs font-semibold text-amber-600 motion-safe:transition-colors motion-safe:duration-150 hover:text-amber-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:text-amber-400 dark:hover:text-amber-300"
                          >
                            Index lại
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
