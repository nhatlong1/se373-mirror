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
      setError("Nội dung tài liệu không được để trống.");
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
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Chỉnh sửa Tài liệu / FAQ / Chính sách"
    >
      <div className="relative flex max-h-[calc(100vh-2rem)] w-full max-w-3xl flex-col rounded-xl border border-edgeStrong/80 bg-surface p-6 text-ink shadow-popover motion-safe:animate-popover">
        <button
          onClick={onClose}
          aria-label="Đóng"
          className="absolute top-4 right-4 cursor-pointer rounded-lg p-1 text-ink-mute motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40"
        >
          <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className="h-4 w-4">
            <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>

        <div className="mb-4 pr-8">
          <div className="flex items-center gap-2">
            <h3 className="text-[15px] font-semibold tracking-tight text-ink">
              Chỉnh sửa Tài liệu / FAQ / Chính sách
            </h3>
            <span className="rounded border border-edgeHair bg-surface-subtle px-2 py-0.5 text-xs font-semibold tabular-nums text-ink-soft">
              v{activeVersion}
            </span>
          </div>
          <p className="mt-0.5 font-mono text-xs text-ink-mute">{docId}</p>
        </div>

        {error && (
          <div className="mb-3 rounded-lg border border-status-urgent/30 bg-status-urgent/[0.08] p-3 text-xs text-status-urgent">
            {error}
          </div>
        )}

        {infoMsg && (
          <div className="mb-3 rounded-lg border border-status-success/30 bg-status-success/10 p-3 text-xs text-status-success">
            {infoMsg}
          </div>
        )}

        {fetching ? (
          <div className="flex-1 flex items-center justify-center py-16 text-ink-mute text-xs">
            Đang tải nội dung tài liệu...
          </div>
        ) : (
          <form
            onSubmit={handleSave}
            className="flex-1 flex flex-col min-h-0 space-y-4"
          >
            <div className="flex-1 flex flex-col min-h-[300px]">
              <label className="block text-xs font-semibold mb-1 text-ink-soft">
                Nội dung văn bản (Markdown / Plaintext / HTML)
              </label>
              <textarea
                value={content}
                onChange={(e) => setContent(e.target.value)}
                placeholder="Nhập nội dung câu hỏi thường gặp, chính sách doanh nghiệp..."
                className="bizcare-scroll w-full flex-1 resize-none rounded-lg border border-edgeHair bg-surface p-4 font-mono text-xs leading-relaxed text-ink motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 hover:border-edgeStrong focus-visible:border-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/25"
                required
              />
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-edgeHair bg-surface-subtle px-2.5 py-2 text-xs text-ink-mute">
              <div>
                <span>
                  Người sửa: <strong className="text-ink-soft">{ownerUsername}</strong>
                </span>
                <span className="mx-2 text-edgeStrong">•</span>
                <span>
                  Số ký tự: <strong className="text-ink-soft tabular-nums">{content.length}</strong>
                </span>
              </div>
              <span className="text-[11px] text-status-high">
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
                  : "Lưu thay đổi & Kích hoạt Index lại"}
              </Button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
