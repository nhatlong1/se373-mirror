"use client";

import React, { useState, useEffect, useCallback } from "react";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { SkeletonCard } from "@/components/ui/Skeleton";
import { portalKbService } from "@/services/portalKbService";
import {
  AuditEvent,
  DocumentManifest,
  DocumentMetadata,
  OperationEvent,
} from "@/types/portal";
import {
  formatPortalStageLabel,
  getFileExtension,
  isEditableTextDoc,
  isTerminalOperationStatus,
  resolveDocumentPortalStatus,
} from "@/components/portal/portalStatus";

interface DocumentDetailDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  workspaceId: string;
  docId: string | null;
  latestOp?: OperationEvent | null;
  onEditClick: (docId: string, version: number, latestVersion: number) => void;
  onReindexClick: (docId: string) => void;
}

function isTextPreviewable(docId: string): boolean {
  return isEditableTextDoc(docId) || getFileExtension(docId) === ".csv";
}

export function DocumentDetailDrawer({
  isOpen,
  onClose,
  workspaceId,
  docId,
  latestOp,
  onEditClick,
  onReindexClick,
}: DocumentDetailDrawerProps) {
  const [manifest, setManifest] = useState<DocumentManifest | null>(null);
  const [versions, setVersions] = useState<DocumentMetadata[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuditEvent[]>([]);
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null);
  const [versionContent, setVersionContent] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [contentLoading, setContentLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadVersionContent = useCallback(
    async (v: number, targetDocId: string) => {
      if (!isTextPreviewable(targetDocId)) {
        setVersionContent(
          "(Tệp định dạng nhị phân PDF/XLSX — không hỗ trợ xem trước trực tiếp dạng văn bản thuần)"
        );
        return;
      }
      setContentLoading(true);
      try {
        const text = await portalKbService.readVersionContent(
          workspaceId,
          targetDocId,
          v
        );
        setVersionContent(text);
      } catch {
        setVersionContent(
          "(Không thể xem trước nội dung tệp hoặc đã xảy ra lỗi tải)"
        );
      } finally {
        setContentLoading(false);
      }
    },
    [workspaceId]
  );

  const terminalOpKey =
    latestOp && isTerminalOperationStatus(latestOp.status)
      ? `${latestOp.op_id}:${latestOp.status}:${latestOp.seq}`
      : "";

  useEffect(() => {
    if (!isOpen || !docId) return;

    let cancelled = false;
    setLoading(true);
    setError(null);
    setVersionContent(null);
    setSelectedVersion(null);
    setAuditEvents([]);

    Promise.all([
      portalKbService.getDocument(workspaceId, docId),
      portalKbService.listVersions(workspaceId, docId).catch(() => []),
      portalKbService.listAuditEvents(workspaceId, docId).catch(() => []),
    ])
      .then(([docManifest, vers, audits]) => {
        if (cancelled) return;
        setManifest(docManifest);
        setVersions(vers);
        setAuditEvents(audits);
        const v = docManifest.active_version || docManifest.latest_version || 1;
        setSelectedVersion(v);
        loadVersionContent(v, docId);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setError(
          err instanceof Error ? err.message : "Không thể tải chi tiết tài liệu"
        );
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [isOpen, docId, workspaceId, terminalOpKey, loadVersionContent]);

  if (!isOpen || !docId) return null;

  const isPlaintext = isEditableTextDoc(docId);
  const isDeleted = (manifest?.state || "").toUpperCase() === "DELETED";

  const activeMeta: DocumentMetadata | null =
    versions.find((v) => v.version === manifest?.active_version) ||
    (versions.length > 0 ? versions[versions.length - 1] : null);

  const resolved = manifest
    ? resolveDocumentPortalStatus(manifest, latestOp)
    : { status: "pending" as const };

  const errorMessage = resolved.errorReason || manifest?.last_error?.message || null;
  const errorStage = resolved.errorStage || manifest?.last_error?.stage || null;
  const errorAt = resolved.errorAt || manifest?.last_error?.at || null;
  const stageText = formatPortalStageLabel(resolved.stage);

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-950/50 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-label="Chi tiết Tài liệu Tri thức"
    >
      <div className="relative flex h-full w-full max-w-2xl flex-col border-l border-slate-900/[0.08] bg-white/90 text-slate-900 shadow-2xl backdrop-blur-xl motion-safe:animate-drawer dark:border-white/[0.08] dark:bg-ink-900/95 dark:text-slate-100">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-900/[0.08] p-5 dark:border-white/[0.08]">
          <div className="min-w-0 pr-4">
            <h3 className="truncate text-base font-bold">
              Chi tiết Tài liệu Tri thức
            </h3>
            <p className="truncate font-mono text-xs text-slate-600 dark:text-slate-400">{docId}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Đóng"
            className="cursor-pointer rounded-lg p-1 text-slate-500 motion-safe:transition-colors motion-safe:duration-150 hover:bg-slate-900/5 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:text-slate-400 dark:hover:bg-white/10 dark:hover:text-slate-200"
          >
            <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className="h-4 w-4">
              <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        {loading ? (
          <div className="flex-1 space-y-4 p-5" aria-busy="true">
            <SkeletonCard />
            <SkeletonCard />
          </div>
        ) : error ? (
          <div className="p-6">
            <div className="rounded-xl border border-rose-500/25 bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-300">
              {error}
            </div>
          </div>
        ) : manifest ? (
          <div className="flex-1 overflow-y-auto p-5 space-y-6">
            {/* Quick Actions */}
            {!isDeleted && (
              <div className="flex items-center gap-2">
                {isPlaintext && (
                  <Button
                    size="sm"
                    onClick={() =>
                      onEditClick(
                        docId,
                        manifest.active_version || manifest.latest_version || 1,
                        manifest.latest_version || manifest.active_version || 1
                      )
                    }
                  >
                    <span className="inline-flex items-center gap-1.5">
                      <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className="h-3.5 w-3.5">
                        <path strokeLinecap="round" strokeLinejoin="round" d="M16.862 4.487l1.687-1.688a1.875 1.875 0 112.652 2.652L10.582 16.07a4.5 4.5 0 01-1.897 1.13L6 18l.8-2.685a4.5 4.5 0 011.13-1.897l8.932-8.931z" />
                      </svg>
                      Sửa FAQ / Chính sách
                    </span>
                  </Button>
                )}
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => onReindexClick(docId)}
                >
                  <span className="inline-flex items-center gap-1.5">
                    <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className="h-3.5 w-3.5">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M4.5 12a7.5 7.5 0 0113.15-4.9L20 9.5m0-5v5h-5m4.5 2.5a7.5 7.5 0 01-13.15 4.9L4 14.5m0 5v-5h5" />
                    </svg>
                    Index lại
                  </span>
                </Button>
              </div>
            )}

            {/* Error reason banner if index failed */}
            {resolved.status === "failed" && errorMessage && (
              <div className="space-y-1 rounded-xl border border-rose-500/25 bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-300">
                <div>
                  <span className="font-semibold">Lỗi index gần nhất:</span>{" "}
                  {errorMessage}
                </div>
                {(errorStage || errorAt) && (
                  <div className="text-[11px] text-rose-600/90 dark:text-rose-300/80">
                    {errorStage ? `Giai đoạn: ${errorStage}` : ""}
                    {errorStage && errorAt ? " • " : ""}
                    {errorAt
                      ? `Thời điểm: ${new Date(errorAt).toLocaleString("vi-VN")}`
                      : ""}
                  </div>
                )}
              </div>
            )}

            {/* Metadata Card */}
            <div className="space-y-2 rounded-xl border border-slate-900/[0.06] bg-slate-900/[0.03] p-4 text-xs dark:border-white/[0.06] dark:bg-white/[0.04]">
              <div className="mb-1 font-semibold text-slate-700 dark:text-slate-300">
                Thông tin chung
              </div>
              <div className="grid grid-cols-2 gap-x-4 gap-y-2">
                <div>
                  <span className="text-slate-600 dark:text-slate-400">Trạng thái Index (S4):</span>{" "}
                  <Badge
                    variant={
                      resolved.status === "indexed"
                        ? "success"
                        : resolved.status === "failed"
                        ? "danger"
                        : resolved.status === "deleted"
                        ? "info"
                        : "warning"
                    }
                    pulseDot={resolved.status === "indexing"}
                  >
                    {resolved.status.toUpperCase()}
                    {resolved.status === "indexing" && stageText
                      ? ` - ${stageText}`
                      : ` (${manifest.state})`}
                  </Badge>
                </div>
                <div>
                  <span className="text-slate-600 dark:text-slate-400">Phiên bản hiện tại:</span>{" "}
                  {manifest.active_version > 0 ? (
                    <>
                      <span className="font-bold">v{manifest.active_version}</span>{" "}
                      (mới nhất: v{manifest.latest_version})
                    </>
                  ) : (
                    <span>
                      Chưa active (mới nhất:{" "}
                      <span className="font-bold">v{manifest.latest_version}</span>)
                    </span>
                  )}
                </div>
                <div>
                  <span className="text-slate-600 dark:text-slate-400">Tên tệp gốc:</span>{" "}
                  <span className="font-medium">
                    {activeMeta?.filename || manifest.doc_id}
                  </span>
                </div>
                <div>
                  <span className="text-slate-600 dark:text-slate-400">Kích thước:</span>{" "}
                  <span>
                    {activeMeta
                      ? `${(activeMeta.size_bytes / 1024).toFixed(1)} KB (${activeMeta.size_bytes} bytes)`
                      : "Không rõ"}
                  </span>
                </div>
                <div>
                  <span className="text-slate-600 dark:text-slate-400">Người khởi tạo / tải:</span>{" "}
                  <span className="font-semibold">
                    {activeMeta?.created_by || "system"}
                  </span>
                </div>
                <div>
                  <span className="text-slate-600 dark:text-slate-400">Thời điểm cập nhật:</span>{" "}
                  <span>
                    {new Date(manifest.updated_at).toLocaleString("vi-VN")}
                  </span>
                </div>
              </div>
              <div className="border-t border-slate-900/[0.08] pt-2 text-[11px] dark:border-white/[0.08]">
                <span className="text-slate-600 dark:text-slate-400">SHA-256:</span>{" "}
                <code className="select-all break-all text-slate-600 dark:text-slate-400">
                  {activeMeta?.sha256 || manifest.active_sha256 || manifest.latest_sha256}
                </code>
              </div>
            </div>

            {/* Version History Table */}
            <div>
              <div className="font-semibold text-xs mb-2">
                Lịch sử phiên bản ({versions.length})
              </div>
              <div className="overflow-hidden rounded-xl border border-slate-900/[0.08] text-xs dark:border-white/[0.08]">
                <table className="w-full text-left">
                  <thead className="border-b border-slate-900/[0.08] bg-slate-900/[0.03] font-semibold text-slate-600 dark:border-white/[0.08] dark:bg-white/[0.04] dark:text-slate-400">
                    <tr>
                      <th className="py-2 px-3">Phiên bản</th>
                      <th className="py-2 px-3">Người tải / sửa</th>
                      <th className="py-2 px-3">Thời điểm</th>
                      <th className="py-2 px-3">Trạng thái</th>
                      <th className="py-2 px-3 text-right">Xem nội dung</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-900/[0.06] dark:divide-white/[0.06]">
                    {versions.length === 0 ? (
                      <tr>
                        <td
                          colSpan={5}
                          className="py-4 text-center text-slate-600 dark:text-slate-400"
                        >
                          Chưa có bản ghi phiên bản
                        </td>
                      </tr>
                    ) : (
                      versions.map((ver) => {
                        const stateUpper = (manifest.state || "").toUpperCase();
                        const isActiveVersion =
                          ver.version === manifest.active_version &&
                          stateUpper === "ACTIVE";
                        const verStatus = isActiveVersion
                          ? "active"
                          : stateUpper === "RETRACTED" &&
                            ver.version === manifest.active_version
                          ? "retracted"
                          : stateUpper === "DELETED"
                          ? "deleted"
                          : ver.version === manifest.latest_version &&
                            stateUpper === "STORED"
                          ? resolved.status === "failed"
                            ? "failed"
                            : "pending"
                          : "superseded";

                        return (
                          <tr
                            key={ver.version}
                            className={`motion-safe:transition-colors motion-safe:duration-150 hover:bg-slate-900/[0.03] dark:hover:bg-white/[0.04] ${
                              selectedVersion === ver.version
                                ? "bg-indigo-500/10"
                                : ""
                            }`}
                          >
                            <td className="py-2 px-3 font-bold">
                              v{ver.version}
                            </td>
                            <td className="py-2 px-3">{ver.created_by}</td>
                            <td className="py-2 px-3 text-slate-600 dark:text-slate-400">
                              {new Date(ver.created_at).toLocaleString("vi-VN")}
                            </td>
                            <td className="py-2 px-3">
                              <span
                                className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                  verStatus === "active"
                                    ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400"
                                    : verStatus === "failed"
                                    ? "bg-rose-500/10 text-rose-700 dark:text-rose-400"
                                    : verStatus === "pending"
                                    ? "bg-amber-500/10 text-amber-700 dark:text-amber-400"
                                    : "bg-slate-900/[0.06] text-slate-600 dark:bg-white/10 dark:text-slate-400"
                                }`}
                              >
                                {verStatus}
                              </span>
                            </td>
                            <td className="py-2 px-3 text-right">
                              <button
                                type="button"
                                onClick={() => {
                                  setSelectedVersion(ver.version);
                                  loadVersionContent(ver.version, docId);
                                }}
                                className="cursor-pointer text-xs font-semibold text-indigo-600 motion-safe:transition-colors motion-safe:duration-150 hover:text-indigo-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:text-indigo-400 dark:hover:text-indigo-300"
                              >
                                {selectedVersion === ver.version
                                  ? "● Đang xem"
                                  : "Xem"}
                              </button>
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </div>

            {/* Content Preview */}
            <div>
              <div className="mb-2 flex items-center justify-between">
                <span className="text-xs font-semibold">
                  Xem trước nội dung (Phiên bản v
                  {selectedVersion ??
                    (manifest.active_version || manifest.latest_version || 1)}
                  )
                </span>
                {contentLoading && (
                  <span className="text-[11px] text-slate-600 dark:text-slate-400">
                    Đang tải nội dung...
                  </span>
                )}
              </div>
              <div className="max-h-60 select-text overflow-y-auto whitespace-pre-wrap rounded-xl border border-white/10 bg-ink-950 p-4 font-mono text-xs leading-relaxed text-slate-200">
                {versionContent || "(Đang tải nội dung...)"}
              </div>
            </div>

            {/* Append-only Audit Trail (S5) */}
            <div>
              <div className="mb-2 text-xs font-semibold">
                Nhật ký kiểm toán / Audit Log ({auditEvents.length})
              </div>
              <div className="overflow-hidden rounded-xl border border-slate-900/[0.08] text-xs dark:border-white/[0.08]">
                {auditEvents.length === 0 ? (
                  <div className="p-4 text-center text-slate-600 dark:text-slate-400">
                    Chưa có sự kiện audit nào được ghi nhận.
                  </div>
                ) : (
                  <div className="divide-y divide-slate-900/[0.06] dark:divide-white/[0.06]">
                    {auditEvents.map((evt) => (
                      <div
                        key={evt.event_id}
                        className="flex items-start justify-between gap-3 p-3"
                      >
                        <div className="space-y-0.5">
                          <div className="flex items-center gap-2">
                            <span className="rounded bg-slate-900/[0.06] px-1.5 py-0.5 font-mono text-[10px] font-bold uppercase dark:bg-white/10">
                              {evt.event}
                            </span>
                            <span className="font-semibold text-slate-700 dark:text-slate-200">
                              v{evt.version}
                            </span>
                            <span className="text-slate-600 dark:text-slate-400">
                              ({evt.from_state} → {evt.to_state})
                            </span>
                          </div>
                          <div className="text-[11px] text-slate-600 dark:text-slate-400">
                            Thực hiện bởi{" "}
                            <span className="font-semibold text-slate-700 dark:text-slate-300">
                              {evt.actor}
                            </span>
                          </div>
                        </div>
                        <div className="whitespace-nowrap text-[11px] text-slate-600 dark:text-slate-400">
                          {new Date(evt.at).toLocaleString("vi-VN")}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
