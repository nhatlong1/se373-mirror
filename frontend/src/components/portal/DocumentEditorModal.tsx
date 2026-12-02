"use client";

import React, { useState, useEffect, useRef } from "react";
import { Button } from "@/components/ui/Button";
import { portalKbService } from "@/services/portalKbService";
import { OperationHandle } from "@/types/portal";

interface DocumentEditorModalProps {
  isOpen: boolean;
  onClose: () => void;
  workspaceId: string;
  docId: string | null;
  activeVersion: number;
  latestVersion: number;
  ownerUsername: string;
  onSaveSuccess: (handle: OperationHandle) => void;
}

export function DocumentEditorModal({
  isOpen,
  onClose,
  workspaceId,
  docId,
  activeVersion,
  latestVersion,
  ownerUsername,
  onSaveSuccess,
}: DocumentEditorModalProps) {
  const [content, setContent] = useState("");
  const [initialContent, setInitialContent] = useState("");
  const [loading, setLoading] = useState(false);
  const [fetching, setFetching] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const closeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (!isOpen || !docId) {
      if (closeTimerRef.current !== null) {
        clearTimeout(closeTimerRef.current);
        closeTimerRef.current = null;
      }
      return;
    }

    let cancelled = false;
    setError(null);
    setInfoMsg(null);
    setFetching(true);
    portalKbService
      .readVersionContent(workspaceId, docId, activeVersion)
      .then((text) => {
        if (cancelled) return;
        setContent(text);
        setInitialContent(text);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setError(
          err instanceof Error
            ? err.message
            : "Không thể tải nội dung hiện tại của tài liệu"
        );
      })
      .finally(() => {
        if (!cancelled) {
          setFetching(false);
        }
      });

    return () => {
      cancelled = true;
      if (closeTimerRef.current !== null) {
        clearTimeout(closeTimerRef.current);
        closeTimerRef.current = null;
      }
    };
  }, [isOpen, docId, activeVersion, workspaceId]);

  if (!isOpen || !docId) return null;

  const nextVersion = Math.max(activeVersion, latestVersion) + 1;

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!content.trim()) {
      setError("Nội dung tài liệu không được để trống (BizCare §2.2.c).");
      return;
    }

    if (content === initialContent) {
      setError(
        "Nội dung chỉnh sửa trùng khớp với phiên bản hiện tại (chưa có thay đổi)."
      );
      return;
    }

    setLoading(true);
    setError(null);
    setInfoMsg(null);

    try {
      const handle = await portalKbService.editDocument(
        workspaceId,
        docId,
        content
      );
      setInfoMsg(
        `Đã gửi thay đổi (Tác vụ: ${handle.op_id.slice(0, 8)}...). Hệ thống đang tạo phiên bản v${nextVersion} và index lại.`
      );
      onSaveSuccess(handle);
      closeTimerRef.current = setTimeout(() => {
        closeTimerRef.current = null;
        setInfoMsg(null);
        onClose();
      }, 700);
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Chỉnh sửa tài liệu thất bại."
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4">
      <div className="relative w-full max-w-3xl bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-2xl shadow-2xl p-6 text-zinc-900 dark:text-zinc-100 flex flex-col max-h-[90vh]">
        <button
          onClick={onClose}
          className="absolute top-4 right-4 text-zinc-400 hover:text-zinc-600 dark:hover:text-zinc-200 text-lg font-bold"
        >
          ✕
        </button>

        <div className="mb-4">
          <div className="flex items-center gap-2">
            <h3 className="text-lg font-bold">
              Chỉnh sửa Tài liệu / FAQ / Chính sách
            </h3>
            <span className="px-2 py-0.5 rounded text-xs font-semibold bg-blue-100 text-blue-700 dark:bg-blue-900/40 dark:text-blue-300">
              v{activeVersion}
            </span>
          </div>
          <p className="text-xs text-zinc-500 font-mono mt-0.5">{docId}</p>
        </div>

        {error && (
          <div className="mb-3 p-3 bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-900/60 rounded-xl text-xs text-red-600 dark:text-red-400">
            {error}
          </div>
        )}

        {infoMsg && (
          <div className="mb-3 p-3 bg-blue-50 dark:bg-blue-950/40 border border-blue-200 dark:border-blue-900/60 rounded-xl text-xs text-blue-700 dark:text-blue-300">
            {infoMsg}
          </div>
        )}

        {fetching ? (
          <div className="flex-1 flex items-center justify-center py-16 text-zinc-400 text-xs">
            Đang tải nội dung tài liệu...
          </div>
        ) : (
          <form
            onSubmit={handleSave}
            className="flex-1 flex flex-col min-h-0 space-y-4"
          >
            <div className="flex-1 flex flex-col min-h-[300px]">
              <label className="block text-xs font-semibold mb-1 text-zinc-600 dark:text-zinc-400">
                Nội dung văn bản (Markdown / Plaintext / HTML)
              </label>
              <textarea
                value={content}
                onChange={(e) => setContent(e.target.value)}
                placeholder="Nhập nội dung câu hỏi thường gặp, chính sách doanh nghiệp..."
                className="flex-1 w-full p-4 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800 font-mono text-xs leading-relaxed resize-none focus:outline-none focus:ring-2 focus:ring-blue-500"
                required
              />
            </div>

            <div className="flex items-center justify-between text-xs text-zinc-500 bg-zinc-50 dark:bg-zinc-800/40 p-2.5 rounded-xl">
              <div>
                <span>
                  Người sửa: <strong>{ownerUsername}</strong>
                </span>
                <span className="mx-2">•</span>
                <span>
                  Số ký tự: <strong>{content.length}</strong>
                </span>
              </div>
              <span className="text-[11px] text-amber-600 dark:text-amber-400">
                Lưu lại sẽ tự động tạo phiên bản v{nextVersion} và reindex
              </span>
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <Button
                type="button"
                variant="ghost"
                onClick={onClose}
                disabled={loading}
              >
                Đóng
              </Button>
              <Button type="submit" disabled={loading || fetching}>
                {loading
                  ? "Đang lưu & Index lại..."
                  : "💾 Lưu thay đổi & Kích hoạt Index lại"}
              </Button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
