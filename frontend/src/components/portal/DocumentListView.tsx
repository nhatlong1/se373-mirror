"use client";

import React, { useState } from "react";
import {
  DocumentError,
  IndexDocumentEntry,
  OperationEvent,
} from "@/types/portal";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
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
      <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 bg-white dark:bg-zinc-900 p-4 rounded-2xl border border-zinc-200 dark:border-zinc-800 shadow-sm">
        <div className="flex flex-1 flex-wrap items-center gap-2">
          <input
            type="text"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            placeholder="🔍 Tìm kiếm tài liệu theo tên..."
            className="flex-1 min-w-[180px] px-3 py-2 text-xs rounded-xl border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
          />
          <select
            value={formatFilter}
            onChange={(e) => setFormatFilter(e.target.value)}
            className="px-3 py-2 text-xs rounded-xl border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800 focus:outline-none"
          >
            <option value="all">Tất cả định dạng</option>
            <option value="plaintext">Plaintext (.txt, .md, .markdown, .html)</option>
            <option value="pdf">PDF (.pdf)</option>
            <option value="table">Bảng (.csv, .xlsx)</option>
          </select>
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="px-3 py-2 text-xs rounded-xl border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800 focus:outline-none"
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
            {loading ? "Đang tải..." : "🔄 Làm mới"}
          </Button>
          <Button size="sm" onClick={onOpenUpload}>
            ➕ Tải tài liệu
          </Button>
        </div>
      </div>

      {/* Error Banner */}
      {error && (
        <div className="p-4 bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-900/60 rounded-2xl flex items-center justify-between text-xs text-red-600 dark:text-red-400">
          <div>
            <span className="font-semibold">Lỗi tải dữ liệu:</span> {error}
          </div>
          <button onClick={onRefresh} className="font-semibold underline ml-4">
            Thử lại
          </button>
        </div>
      )}

      {/* Document Table */}
      <div className="bg-white dark:bg-zinc-900 rounded-2xl border border-zinc-200 dark:border-zinc-800 shadow-sm overflow-hidden">
        {loading && documents.length === 0 ? (
          <div className="py-20 text-center text-zinc-400 text-xs">
            <div className="inline-block animate-spin rounded-full h-6 w-6 border-2 border-blue-600 border-t-transparent mb-2" />
            <div>Đang tải danh sách tri thức của workspace...</div>
          </div>
        ) : filteredDocs.length === 0 ? (
          <div className="py-16 text-center px-4">
            <div className="text-4xl mb-3">📚</div>
            <div className="text-sm font-semibold text-zinc-700 dark:text-zinc-300 mb-1">
              {documents.length === 0
                ? "Chưa có tài liệu tri thức nào trong Workspace này"
                : "Không tìm thấy tài liệu phù hợp với bộ lọc"}
            </div>
            <p className="text-xs text-zinc-400 max-w-md mx-auto mb-4">
              {documents.length === 0
                ? "Tải lên tài liệu chính sách, FAQ, thực đơn hoặc bảng giá để AI Agent có thể tra cứu và giải đáp tự động cho khách hàng."
                : "Hãy thử thay đổi từ khóa tìm kiếm hoặc bỏ chọn các bộ lọc trạng thái."}
            </p>
            {documents.length === 0 && (
              <Button size="sm" onClick={onOpenUpload}>
                ➕ Tải tài liệu đầu tiên
              </Button>
            )}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-zinc-50 dark:bg-zinc-800/60 border-b border-zinc-200 dark:border-zinc-800 text-zinc-500 font-semibold uppercase text-[10px] tracking-wider">
                <tr>
                  <th className="py-3 px-4">Mã tài liệu / Đường dẫn</th>
                  <th className="py-3 px-3">Nhóm định dạng</th>
                  <th className="py-3 px-3">Phiên bản</th>
                  <th className="py-3 px-3">Trạng thái Index (S4)</th>
                  <th className="py-3 px-3">Cập nhật lần cuối</th>
                  <th className="py-3 px-4 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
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
                      className="hover:bg-zinc-50 dark:hover:bg-zinc-800/40 transition-colors"
                    >
                      <td className="py-3 px-4">
                        <button
                          onClick={() => onSelectDoc(doc.doc_id)}
                          className="font-medium text-blue-600 dark:text-blue-400 hover:underline text-left block truncate max-w-xs sm:max-w-md"
                        >
                          {doc.doc_id}
                        </button>
                      </td>
                      <td className="py-3 px-3">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[10px] font-semibold border ${
                            fmt.group === "plaintext"
                              ? "bg-purple-50 text-purple-700 border-purple-200 dark:bg-purple-950/30 dark:text-purple-300 dark:border-purple-800"
                              : fmt.group === "pdf"
                              ? "bg-red-50 text-red-700 border-red-200 dark:bg-red-950/30 dark:text-red-300 dark:border-red-800"
                              : fmt.group === "table"
                              ? "bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/30 dark:text-emerald-300 dark:border-emerald-800"
                              : "bg-zinc-50 text-zinc-700 border-zinc-200"
                          }`}
                        >
                          {fmt.label}
                        </span>
                      </td>
                      <td className="py-3 px-3">
                        {doc.active_version > 0 ? (
                          <>
                            <span className="font-semibold text-zinc-700 dark:text-zinc-300">
                              v{doc.active_version}
                            </span>
                            {doc.latest_version > doc.active_version && (
                              <span className="text-[10px] text-zinc-400 ml-1">
                                (mới: v{doc.latest_version})
                              </span>
                            )}
                          </>
                        ) : (
                          <span className="text-zinc-500">
                            Chưa active
                            {doc.latest_version > 0 && (
                              <span className="text-[10px] text-zinc-400 ml-1">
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
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium border bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/20">
                            <span className="animate-spin text-xs">⏳</span>
                            Đang index{stageText ? ` (${stageText})` : "..."}
                          </span>
                        ) : resolved.status === "failed" ? (
                          <div className="inline-flex items-center gap-1.5 flex-wrap">
                            <Badge variant="danger">Lỗi index</Badge>
                            {resolved.errorReason && (
                              <span
                                title={resolved.errorReason}
                                className="text-[10px] text-red-500 max-w-[180px] truncate"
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
                      <td className="py-3 px-3 text-zinc-500">
                        {new Date(doc.updated_at).toLocaleString("vi-VN", {
                          dateStyle: "short",
                          timeStyle: "short",
                        })}
                      </td>
                      <td className="py-3 px-4 text-right space-x-2">
                        <button
                          onClick={() => onSelectDoc(doc.doc_id)}
                          className="text-zinc-600 dark:text-zinc-300 hover:text-blue-600 font-semibold text-xs"
                        >
                          Chi tiết
                        </button>
                        {isPlaintext && !isDeleted && (
                          <button
                            onClick={() => onEditDoc(doc.doc_id, targetVer, latestVer)}
                            className="text-blue-600 hover:text-blue-800 dark:text-blue-400 font-semibold text-xs"
                          >
                            Sửa FAQ
                          </button>
                        )}
                        {!isDeleted && (
                          <button
                            onClick={() => onReindexDoc(doc.doc_id)}
                            className="text-amber-600 hover:text-amber-800 dark:text-amber-400 font-semibold text-xs"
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
