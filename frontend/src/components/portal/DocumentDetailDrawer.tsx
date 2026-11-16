"use client";

import React, { useState, useEffect } from "react";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { portalKbService } from "@/services/portalKbService";
import { DocumentManifest, DocumentMetadata, OperationHandle } from "@/types/portal";

interface DocumentDetailDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  workspaceId: string;
  docId: string | null;
  onEditClick: (docId: string, version: number) => void;
  onReindexClick: (docId: string) => void;
}

export function DocumentDetailDrawer({
  isOpen,
  onClose,
  workspaceId,
  docId,
  onEditClick,
  onReindexClick,
}: DocumentDetailDrawerProps) {
  const [manifest, setManifest] = useState<DocumentManifest | null>(null);
  const [versions, setVersions] = useState<DocumentMetadata[]>([]);
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null);
  const [versionContent, setVersionContent] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [contentLoading, setContentLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (isOpen && docId) {
      setLoading(true);
      setError(null);
      setVersionContent(null);
      setSelectedVersion(null);

      Promise.all([
        portalKbService.getDocument(workspaceId, docId),
        portalKbService.listVersions(workspaceId, docId).catch(() => []),
      ])
        .then(([docManifest, vers]) => {
          setManifest(docManifest);
          setVersions(vers);
          const v = docManifest.active_version || 1;
          setSelectedVersion(v);
          loadVersionContent(v, docId);
        })
        .catch((err: unknown) => {
          setError(err instanceof Error ? err.message : "Không thể tải chi tiết tài liệu");
        })
        .finally(() => {
          setLoading(false);
        });
    }
  }, [isOpen, docId, workspaceId]);

  const loadVersionContent = async (v: number, targetDocId: string) => {
    setContentLoading(true);
    try {
      const text = await portalKbService.readVersionContent(workspaceId, targetDocId, v);
      setVersionContent(text);
    } catch {
      setVersionContent("(Không thể xem trước nội dung tệp nhị phân hoặc đã xảy ra lỗi tải)");
    } finally {
      setContentLoading(false);
    }
  };

  if (!isOpen || !docId) return null;

  const isPlaintext =
    docId.endsWith(".txt") ||
    docId.endsWith(".md") ||
    docId.endsWith(".markdown") ||
    docId.endsWith(".html");

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/50 backdrop-blur-sm">
      <div className="relative w-full max-w-2xl bg-white dark:bg-zinc-900 border-l border-zinc-200 dark:border-zinc-800 shadow-2xl flex flex-col h-full text-zinc-900 dark:text-zinc-100">
        {/* Header */}
        <div className="p-5 border-b border-zinc-200 dark:border-zinc-800 flex items-center justify-between">
          <div className="min-w-0 pr-4">
            <h3 className="text-base font-bold truncate">Chi tiết Tài liệu Tri thức</h3>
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
            <div className="flex items-center gap-2">
              {isPlaintext && (
                <Button
                  size="sm"
                  onClick={() => onEditClick(docId, manifest.active_version)}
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

            {/* Metadata Card */}
            <div className="bg-zinc-50 dark:bg-zinc-800/40 border border-zinc-200 dark:border-zinc-800 rounded-xl p-4 text-xs space-y-2">
              <div className="font-semibold text-zinc-700 dark:text-zinc-300 mb-1">
                Thông tin chung
              </div>
              <div className="grid grid-cols-2 gap-y-2">
                <div>
                  <span className="text-zinc-400">Trạng thái:</span>{" "}
                  <Badge
                    variant={
                      manifest.state === "indexed"
                        ? "success"
                        : manifest.state === "failed"
                        ? "danger"
                        : "warning"
                    }
                  >
                    {manifest.state.toUpperCase()}
                  </Badge>
                </div>
                <div>
                  <span className="text-zinc-400">Phiên bản hiện tại:</span>{" "}
                  <span className="font-bold">v{manifest.active_version}</span> (mới nhất: v{manifest.latest_version})
                </div>
                <div>
                  <span className="text-zinc-400">Tên tệp gốc:</span>{" "}
                  <span className="font-medium">{manifest.metadata.filename}</span>
                </div>
                <div>
                  <span className="text-zinc-400">Kích thước:</span>{" "}
                  <span>{(manifest.metadata.size_bytes / 1024).toFixed(1)} KB ({manifest.metadata.size_bytes} bytes)</span>
                </div>
                <div>
                  <span className="text-zinc-400">Người khởi tạo:</span>{" "}
                  <span className="font-semibold">{manifest.metadata.created_by}</span>
                </div>
                <div>
                  <span className="text-zinc-400">Thời điểm tạo:</span>{" "}
                  <span>{new Date(manifest.metadata.created_at).toLocaleString("vi-VN")}</span>
                </div>
              </div>
              <div className="pt-2 border-t border-zinc-200 dark:border-zinc-700 text-[11px]">
                <span className="text-zinc-400">SHA-256:</span>{" "}
                <code className="text-zinc-600 dark:text-zinc-400 break-all select-all">
                  {manifest.metadata.sha256}
                </code>
              </div>
            </div>

            {/* Version History Table (S4 / S5 audit trail) */}
            <div>
              <div className="font-semibold text-xs mb-2">
                Lịch sử phiên bản & Nhật ký kiểm toán ({manifest.history.length || versions.length})
              </div>
              <div className="border border-zinc-200 dark:border-zinc-800 rounded-xl overflow-hidden text-xs">
                <table className="w-full text-left">
                  <thead className="bg-zinc-50 dark:bg-zinc-800/60 border-b border-zinc-200 dark:border-zinc-800 text-zinc-500 font-semibold">
                    <tr>
                      <th className="py-2 px-3">Phiên bản</th>
                      <th className="py-2 px-3">Người sửa</th>
                      <th className="py-2 px-3">Thời gian</th>
                      <th className="py-2 px-3">Trạng thái</th>
                      <th className="py-2 px-3 text-right">Xem nội dung</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
                    {manifest.history.map((hist) => (
                      <tr
                        key={hist.version}
                        className={`hover:bg-zinc-50 dark:hover:bg-zinc-800/30 ${
                          selectedVersion === hist.version
                            ? "bg-blue-50/50 dark:bg-blue-950/20"
                            : ""
                        }`}
                      >
                        <td className="py-2 px-3 font-bold">v{hist.version}</td>
                        <td className="py-2 px-3">{hist.created_by}</td>
                        <td className="py-2 px-3 text-zinc-500">
                          {new Date(hist.created_at).toLocaleDateString("vi-VN")}
                        </td>
                        <td className="py-2 px-3">
                          <span
                            className={`px-1.5 py-0.5 rounded text-[10px] font-semibold ${
                              hist.status === "active"
                                ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-400"
                                : "bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400"
                            }`}
                          >
                            {hist.status}
                          </span>
                        </td>
                        <td className="py-2 px-3 text-right">
                          <button
                            onClick={() => {
                              setSelectedVersion(hist.version);
                              loadVersionContent(hist.version, docId);
                            }}
                            className="text-blue-600 hover:text-blue-800 dark:text-blue-400 text-xs font-semibold"
                          >
                            {selectedVersion === hist.version ? "● Đang xem" : "Xem"}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* Content Preview */}
            <div>
              <div className="flex items-center justify-between mb-2">
                <span className="font-semibold text-xs">
                  Xem trước nội dung (Phiên bản v{selectedVersion ?? manifest.active_version})
                </span>
                {contentLoading && (
                  <span className="text-[11px] text-zinc-400">Đang tải nội dung...</span>
                )}
              </div>
              <div className="bg-zinc-950 text-zinc-200 font-mono text-xs p-4 rounded-xl max-h-60 overflow-y-auto leading-relaxed border border-zinc-800 whitespace-pre-wrap select-text">
                {versionContent || "(Đang tải nội dung...)"}
              </div>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
