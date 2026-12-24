"use client";
import { X } from "lucide-react";

import React, { useState, useEffect, useId, useRef } from "react";
import { Button } from "@/components/ui/Button";
import { ModalDialog } from "@/components/ui/ModalDialog";
import { LiveBanner } from "@/components/ui/LiveBanner";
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

export function DocumentEditorModal(props: DocumentEditorModalProps) {
  if (!props.isOpen || !props.docId) return null;
  const baseVersion = props.activeVersion > 0 ? props.activeVersion : props.latestVersion || 1;
  return (
    <DocumentEditorModalContent
      key={`${props.workspaceId}:${props.docId}:${baseVersion}`}
      {...props}
      docId={props.docId}
      baseVersion={baseVersion}
    />
  );
}

function DocumentEditorModalContent({
  isOpen,
  onClose,
  workspaceId,
  docId,
  activeVersion,
  latestVersion,
  ownerUsername,
  onSaveSuccess,
  baseVersion,
}: DocumentEditorModalProps & { docId: string; baseVersion: number }) {
  const textareaId = useId();
  const [content, setContent] = useState("");
  const [initialContent, setInitialContent] = useState("");
  const [loading, setLoading] = useState(false);
  const [fetching, setFetching] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const closeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    let cancelled = false;
    portalKbService
      .readVersionContent(workspaceId, docId, baseVersion)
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
  }, [docId, baseVersion, workspaceId]);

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
    <ModalDialog
      isOpen={isOpen && Boolean(docId)}
      onClose={onClose}
      disableDismiss={loading}
      closeOnBackdropClick={false}
      backdropClassName="bg-black/60 z-[60]"
      panelClassName="relative flex max-h-[calc(100vh-2rem)] w-full max-w-3xl flex-col rounded-xl border border-edgeStrong/80 bg-surface p-6 text-ink shadow-popover motion-safe:animate-popover"
    >
      {({ titleId }) => (
        <>
          <button
            type="button"
            onClick={onClose}
            disabled={loading}
            aria-label="Đóng"
            className="absolute top-4 right-4 cursor-pointer rounded-lg p-1 text-ink-mute motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle hover:text-ink bizcare-focus disabled:cursor-not-allowed disabled:opacity-50"
          >
            <X className="h-4 w-4" strokeWidth={2} aria-hidden="true" />
          </button>

          <div className="mb-4 pr-8">
            <div className="flex items-center gap-2">
              <h2 id={titleId} className="text-[15px] font-semibold tracking-tight text-ink">
                Chỉnh sửa Tài liệu / FAQ / Chính sách
              </h2>
              <span className="rounded border border-edgeHair bg-surface-subtle px-2 py-0.5 text-xs font-semibold tabular-nums text-ink-soft">
                v{baseVersion}
              </span>
            </div>
            <p className="mt-0.5 font-mono text-xs text-ink-mute">{docId}</p>
          </div>

          {error && (
            <LiveBanner tone="error" className="mb-3">
              {error}
            </LiveBanner>
          )}

          {infoMsg && (
            <LiveBanner tone="success" className="mb-3">
              {infoMsg}
            </LiveBanner>
          )}

          {fetching ? (
            <LiveBanner
              tone="info"
              unstyled
              className="flex-1 flex items-center justify-center py-16 text-ink-mute text-xs"
            >
              Đang tải nội dung tài liệu...
            </LiveBanner>
          ) : (
            <form
              onSubmit={handleSave}
              className="flex-1 flex flex-col min-h-0 space-y-4"
            >
              <div className="flex-1 flex flex-col min-h-[300px]">
                <label
                  htmlFor={textareaId}
                  className="block text-xs font-semibold mb-1 text-ink-soft"
                >
                  Nội dung văn bản (Markdown / Plaintext / HTML)
                </label>
                <textarea
                  id={textareaId}
                  value={content}
                  onChange={(e) => setContent(e.target.value)}
                  placeholder="Nhập nội dung câu hỏi thường gặp, chính sách doanh nghiệp..."
                  className="bizcare-scroll w-full flex-1 resize-none rounded-lg border border-edgeControl bg-surface p-4 font-mono text-xs leading-relaxed text-ink motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 hover:border-edgeStrong focus-visible:border-accent bizcare-focus"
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
        </>
      )}
    </ModalDialog>
  );
}
