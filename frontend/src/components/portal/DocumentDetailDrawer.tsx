"use client";

import React, { useState, useEffect, useCallback } from "react";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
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
    <div className="fixed inset-0 z-50 flex justify-end bg-black/50 backdrop-blur-sm">
      <div className="relative w-full max-w-2xl bg-white dark:bg-zinc-900 border-l border-zinc-200 dark:border-zinc-800 shadow-2xl flex flex-col h-full text-zinc-900 dark:text-zinc-100">
        {/* Header */}
        <div className="p-5 border-b border-zinc-200 dark:border-zinc-800 flex items-center justify-between">
          <div className="min-w-0 pr-4">
            <h3 className="text-base font-bold truncate">
              Chi tiết Tài liệu Tri thức
            </h3>
            <p className="text-xs text-zinc-500 font-mono truncate">{docId}</p>
          </div>
          <button
            onClick={onClose}
            className="text-zinc-400 hover:text-zinc-600 dark:hover:text-zinc-200 text-lg font-bold"
          >
            ✕
          </button>
        </div>

        {loading ? (
          <div className="flex-1 flex items-center justify-center text-zinc-400 text-xs">
            Đang tải dữ liệu tài liệu...
          </div>
        ) : error ? (
          <div className="p-6">
            <div className="p-3 bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-900/60 rounded-xl text-xs text-red-600 dark:text-red-400">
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
                    ✏️ Sửa FAQ / Chính sách
                  </Button>
                )}
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => onReindexClick(docId)}
                >
                  🔄 Index lại
                </Button>
              </div>
            )}

            {/* Error reason banner if index failed */}
            {resolved.status === "failed" && errorMessage && (
              <div className="p-3 bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-900/60 rounded-xl text-xs text-red-600 dark:text-red-400 space-y-1">
                <div>
                  <span className="font-semibold">Lỗi index gần nhất:</span>{" "}
                  {errorMessage}
                </div>
                {(errorStage || errorAt) && (
                  <div className="text-[11px] text-red-500/90 dark:text-red-400/80">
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
            <div className="bg-zinc-50 dark:bg-zinc-800/40 border border-zinc-200 dark:border-zinc-800 rounded-xl p-4 text-xs space-y-2">
              <div className="font-semibold text-zinc-700 dark:text-zinc-300 mb-1">
                Thông tin chung
              </div>
              <div className="grid grid-cols-2 gap-y-2 gap-x-4">
                <div>
                  <span className="text-zinc-400">Trạng thái Index (S4):</span>{" "}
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
                  >
                    {resolved.status.toUpperCase()}
                    {resolved.status === "indexing" && stageText
                      ? ` - ${stageText}`
                      : ` (${manifest.state})`}
                  </Badge>
                </div>
                <div>
                  <span className="text-zinc-400">Phiên bản hiện tại:</span>{" "}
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
                  <span className="text-zinc-400">Tên tệp gốc:</span>{" "}
                  <span className="font-medium">
                    {activeMeta?.filename || manifest.doc_id}
                  </span>
                </div>
                <div>
                  <span className="text-zinc-400">Kích thước:</span>{" "}
                  <span>
                    {activeMeta
                      ? `${(activeMeta.size_bytes / 1024).toFixed(1)} KB (${activeMeta.size_bytes} bytes)`
                      : "Không rõ"}
                  </span>
                </div>
                <div>
                  <span className="text-zinc-400">Người khởi tạo / tải:</span>{" "}
                  <span className="font-semibold">
                    {activeMeta?.created_by || "system"}
                  </span>
                </div>
                <div>
                  <span className="text-zinc-400">Thời điểm cập nhật:</span>{" "}
                  <span>
                    {new Date(manifest.updated_at).toLocaleString("vi-VN")}
                  </span>
                </div>
              </div>
              <div className="pt-2 border-t border-zinc-200 dark:border-zinc-700 text-[11px]">
                <span className="text-zinc-400">SHA-256:</span>{" "}
                <code className="text-zinc-600 dark:text-zinc-400 break-all select-all">
                  {activeMeta?.sha256 || manifest.active_sha256 || manifest.latest_sha256}
                </code>
              </div>
            </div>

            {/* Version History Table */}
            <div>
              <div className="font-semibold text-xs mb-2">
                Lịch sử phiên bản ({versions.length})
              </div>
              <div className="border border-zinc-200 dark:border-zinc-800 rounded-xl overflow-hidden text-xs">
                <table className="w-full text-left">
                  <thead className="bg-zinc-50 dark:bg-zinc-800/60 border-b border-zinc-200 dark:border-zinc-800 text-zinc-500 font-semibold">
                    <tr>
                      <th className="py-2 px-3">Phiên bản</th>
                      <th className="py-2 px-3">Người tải / sửa</th>
                      <th className="py-2 px-3">Thời điểm</th>
                      <th className="py-2 px-3">Trạng thái</th>
                      <th className="py-2 px-3 text-right">Xem nội dung</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
                    {versions.length === 0 ? (
                      <tr>
                        <td
                          colSpan={5}
                          className="py-4 text-center text-zinc-400"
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
                            className={`hover:bg-zinc-50 dark:hover:bg-zinc-800/30 ${
                              selectedVersion === ver.version
                                ? "bg-blue-50/50 dark:bg-blue-950/20"
                                : ""
                            }`}
                          >
                            <td className="py-2 px-3 font-bold">
                              v{ver.version}
                            </td>
                            <td className="py-2 px-3">{ver.created_by}</td>
                            <td className="py-2 px-3 text-zinc-500">
                              {new Date(ver.created_at).toLocaleString("vi-VN")}
                            </td>
                            <td className="py-2 px-3">
                              <span
                                className={`px-1.5 py-0.5 rounded text-[10px] font-semibold ${
                                  verStatus === "active"
                                    ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-400"
                                    : verStatus === "failed"
                                    ? "bg-red-100 text-red-700 dark:bg-red-950/40 dark:text-red-400"
                                    : verStatus === "pending"
                                    ? "bg-amber-100 text-amber-700 dark:bg-amber-950/40 dark:text-amber-400"
                                    : "bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400"
                                }`}
                              >
                                {verStatus}
                              </span>
                            </td>
                            <td className="py-2 px-3 text-right">
                              <button
                                onClick={() => {
                                  setSelectedVersion(ver.version);
                                  loadVersionContent(ver.version, docId);
                                }}
                                className="text-blue-600 hover:text-blue-800 dark:text-blue-400 text-xs font-semibold"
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
              <div className="flex items-center justify-between mb-2">
                <span className="font-semibold text-xs">
                  Xem trước nội dung (Phiên bản v
                  {selectedVersion ??
                    (manifest.active_version || manifest.latest_version || 1)}
                  )
                </span>
                {contentLoading && (
                  <span className="text-[11px] text-zinc-400">
                    Đang tải nội dung...
                  </span>
                )}
              </div>
              <div className="bg-zinc-950 text-zinc-200 font-mono text-xs p-4 rounded-xl max-h-60 overflow-y-auto leading-relaxed border border-zinc-800 whitespace-pre-wrap select-text">
                {versionContent || "(Đang tải nội dung...)"}
              </div>
            </div>

            {/* Append-only Audit Trail (S5) */}
            <div>
              <div className="font-semibold text-xs mb-2">
                Nhật ký kiểm toán / Audit Log ({auditEvents.length})
              </div>
              <div className="border border-zinc-200 dark:border-zinc-800 rounded-xl overflow-hidden text-xs">
                {auditEvents.length === 0 ? (
                  <div className="p-4 text-center text-zinc-400">
                    Chưa có sự kiện audit nào được ghi nhận.
                  </div>
                ) : (
                  <div className="divide-y divide-zinc-200 dark:divide-zinc-800">
                    {auditEvents.map((evt) => (
                      <div
                        key={evt.event_id}
                        className="p-3 flex items-start justify-between gap-3"
                      >
                        <div className="space-y-0.5">
                          <div className="flex items-center gap-2">
                            <span className="px-1.5 py-0.5 rounded bg-zinc-100 dark:bg-zinc-800 font-mono text-[10px] font-bold uppercase">
                              {evt.event}
                            </span>
                            <span className="font-semibold text-zinc-700 dark:text-zinc-200">
                              v{evt.version}
                            </span>
                            <span className="text-zinc-400">
                              ({evt.from_state} → {evt.to_state})
                            </span>
                          </div>
                          <div className="text-[11px] text-zinc-500">
                            Thực hiện bởi{" "}
                            <span className="font-semibold text-zinc-700 dark:text-zinc-300">
                              {evt.actor}
                            </span>
                          </div>
                        </div>
                        <div className="text-[11px] text-zinc-400 whitespace-nowrap">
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
