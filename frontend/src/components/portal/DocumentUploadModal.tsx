"use client";

import React, { useState, useEffect, useRef } from "react";
import { Button } from "@/components/ui/Button";
import { portalKbService } from "@/services/portalKbService";
import { OperationHandle } from "@/types/portal";
import {
  getFileExtension,
  isSupportedUploadFile,
  MAX_UPLOAD_SIZE_BYTES,
} from "@/components/portal/portalStatus";

interface DocumentUploadModalProps {
  isOpen: boolean;
  onClose: () => void;
  workspaceId: string;
  ownerUsername: string;
  /** When set, the modal replaces the file of this existing document (doc_id is locked). */
  lockedDocId?: string | null;
  onUploadSuccess: (handle: OperationHandle) => void;
}

export function DocumentUploadModal({
  isOpen,
  onClose,
  workspaceId,
  ownerUsername,
  lockedDocId,
  onUploadSuccess,
}: DocumentUploadModalProps) {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [customDocId, setCustomDocId] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const closeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const isReplaceMode = Boolean(lockedDocId && lockedDocId.trim().length > 0);

  useEffect(() => {
    if (!isOpen) {
      if (closeTimerRef.current !== null) {
        clearTimeout(closeTimerRef.current);
        closeTimerRef.current = null;
      }
      setSelectedFile(null);
      setCustomDocId("");
      setError(null);
      setInfoMsg(null);
      setIsDragging(false);
      return;
    }
    // Fresh cycle: seed the locked id in replace mode and clear any leftovers.
    setCustomDocId(lockedDocId?.trim() ?? "");
    setSelectedFile(null);
    setError(null);
    setInfoMsg(null);
    setIsDragging(false);
  }, [isOpen, lockedDocId]);

  // Clean up the auto-close timer when the modal unmounts.
  useEffect(() => {
    return () => {
      if (closeTimerRef.current !== null) {
        clearTimeout(closeTimerRef.current);
        closeTimerRef.current = null;
      }
    };
  }, []);

  // Escape closes the modal unless an upload is in flight.
  useEffect(() => {
    if (!isOpen || loading) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isOpen, loading, onClose]);

  if (!isOpen) return null;

  const validateAndSelectFile = (file: File | null) => {
    setError(null);
    setInfoMsg(null);
    if (!file) {
      setSelectedFile(null);
      return;
    }

    if (file.size === 0) {
      setError(
        "Tệp rỗng (0 bytes). Hệ thống không nhận tệp rỗng."
      );
      setSelectedFile(null);
      return;
    }

    if (file.size > MAX_UPLOAD_SIZE_BYTES) {
      setError(
        `Kích thước tệp (${(file.size / (1024 * 1024)).toFixed(1)} MB) vượt quá giới hạn tối đa 50 MB.`
      );
      setSelectedFile(null);
      return;
    }

    if (!isSupportedUploadFile(file.name)) {
      const ext = getFileExtension(file.name) || "(không có đuôi)";
      setError(
        `Định dạng tệp '${ext}' không được hỗ trợ. Chỉ chấp nhận 4 nhóm: Plaintext (.txt, .md, .markdown, .html), PDF (.pdf), CSV (.csv), XLSX (.xlsx).`
      );
      setSelectedFile(null);
      return;
    }

    setSelectedFile(file);
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file =
      e.target.files && e.target.files.length > 0 ? e.target.files[0] : null;
    validateAndSelectFile(file);
  };

  const handleDragOver = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    if (!isDragging) setIsDragging(true);
  };

  const handleDragLeave = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDragging(false);
  };

  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDragging(false);
    const file =
      e.dataTransfer.files && e.dataTransfer.files.length > 0
        ? e.dataTransfer.files[0]
        : null;
    validateAndSelectFile(file);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile) {
      setError("Vui lòng chọn một tệp tài liệu hợp lệ.");
      return;
    }

    const effectiveDocId = isReplaceMode ? lockedDocId!.trim() : customDocId.trim();

    if (!isReplaceMode) {
      if (effectiveDocId.length > 0 && !isSupportedUploadFile(effectiveDocId)) {
        setError(
          "Mã tài liệu tùy chỉnh cần có phần mở rộng hợp lệ (.txt, .md, .markdown, .html, .pdf, .csv, .xlsx)."
        );
        return;
      }
    }

    setLoading(true);
    setError(null);
    setInfoMsg(null);

    try {
      const handle = await portalKbService.uploadDocument(
        workspaceId,
        selectedFile,
        effectiveDocId || undefined
      );

      setInfoMsg(
        `Đã tiếp nhận tệp (Mã tác vụ: ${handle.op_id.slice(0, 8)}...). Hệ thống đang kiểm tra trùng lặp và xử lý index.`
      );
      onUploadSuccess(handle);
      closeTimerRef.current = setTimeout(() => {
        closeTimerRef.current = null;
        setSelectedFile(null);
        setCustomDocId("");
        setInfoMsg(null);
        onClose();
      }, 700);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Tải lên tài liệu thất bại.");
    } finally {
      setLoading(false);
    }
  };

  const title = isReplaceMode
    ? "Cập nhật tệp phiên bản mới"
    : "Tải Tài liệu Tri thức Mới";

  const lockedExt = isReplaceMode ? getFileExtension(lockedDocId!) : "";
  const selectedExt = selectedFile ? getFileExtension(selectedFile.name) : "";
  const showExtMismatch = Boolean(
    isReplaceMode &&
      selectedFile &&
      lockedExt &&
      selectedExt &&
      lockedExt !== selectedExt
  );

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onClick={(e) => {
        if (e.target === e.currentTarget && !loading) onClose();
      }}
    >
      <div className="relative max-h-[calc(100vh-2rem)] w-full max-w-lg overflow-y-auto rounded-xl border border-edgeStrong/80 bg-surface p-6 text-ink shadow-popover motion-safe:animate-popover">
        <button
          type="button"
          onClick={onClose}
          disabled={loading}
          aria-label="Đóng"
          className="absolute right-4 top-4 cursor-pointer rounded-lg p-1 text-ink-mute motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40 disabled:cursor-not-allowed disabled:opacity-50"
        >
          <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className="h-4 w-4">
            <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>

        <h3 className="mb-1 pr-8 text-[15px] font-semibold tracking-tight text-ink">{title}</h3>
        <p className="mb-4 text-xs text-ink-soft">
          {isReplaceMode
            ? "Tải lên tệp mới cho tài liệu đã có. Hệ thống sẽ tạo phiên bản kế tiếp và index lại."
            : "Hỗ trợ 4 nhóm định dạng: Plaintext (.txt, .md, .markdown, .html), PDF (.pdf), CSV (.csv), XLSX (.xlsx). Tối đa 50 MB."}
        </p>

        {isReplaceMode && (
          <div className="mb-4 flex items-start gap-2.5 rounded-lg border border-accent/25 bg-accent-soft px-3.5 py-2.5 text-xs">
            <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.8} className="mt-0.5 h-4 w-4 shrink-0 text-accent-ink">
              <path strokeLinecap="round" strokeLinejoin="round" d="M16.5 3.75V16.5L12 12l-4.5 4.5V3.75m9 0H18A2.25 2.25 0 0120.25 6v12A2.25 2.25 0 0118 20.25H6A2.25 2.25 0 013.75 18V6A2.25 2.25 0 016 3.75h1.5m9 0h-9" />
            </svg>
            <div className="min-w-0">
              <div className="font-semibold text-ink">Tài liệu sẽ được cập nhật</div>
              <div className="mt-0.5 truncate font-mono text-[11.5px] text-accent-ink" title={lockedDocId!}>
                {lockedDocId}
              </div>
              <div className="mt-1 text-[11px] leading-relaxed text-ink-soft">
                Tệp mới sẽ tạo phiên bản kế tiếp và tự động index lại. Chấp nhận .pdf, .xlsx, .csv, .md, .txt, .html (tối đa 50 MB).
              </div>
            </div>
          </div>
        )}

        <div aria-live="polite" aria-atomic="true">
          {error && (
            <div className="mb-4 rounded-lg border border-status-urgent/30 bg-status-urgent/[0.08] p-3 text-xs text-status-urgent">
              {error}
            </div>
          )}

          {infoMsg && (
            <div className="mb-4 rounded-lg border border-status-success/30 bg-status-success/10 p-3 text-xs text-status-success">
              {infoMsg}
            </div>
          )}
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div
            onDragOver={handleDragOver}
            onDragLeave={handleDragLeave}
            onDrop={handleDrop}
            className={`rounded-xl border-2 border-dashed p-6 text-center motion-safe:transition-[border-color,background-color] motion-safe:duration-150 ${
              isDragging
                ? "border-accent bg-accent-soft"
                : "border-edgeHair bg-surface-subtle/60 hover:border-accent/50"
            }`}
          >
            <input
              type="file"
              id="file-upload"
              accept=".txt,.md,.markdown,.html,.pdf,.csv,.xlsx"
              onChange={handleFileChange}
              className="hidden"
            />
            <label htmlFor="file-upload" className="block cursor-pointer">
              <svg
                aria-hidden="true"
                fill="none"
                viewBox="0 0 24 24"
                stroke="currentColor"
                strokeWidth={1.6}
                className="mx-auto mb-2 h-8 w-8 text-accent-ink"
              >
                <path strokeLinecap="round" strokeLinejoin="round" d="M3.75 9.75V6a2.25 2.25 0 012.25-2.25h3.31c.597 0 1.17.237 1.591.659l1.09 1.09c.421.422.994.659 1.59.659h5.169A2.25 2.25 0 0121 8.25v9.75a2.25 2.25 0 01-2.25 2.25H5.25A2.25 2.25 0 013 18V9.75z" />
              </svg>
              {selectedFile ? (
                <div>
                  <div className="text-sm font-semibold text-ink">
                    {selectedFile.name}
                  </div>
                  <div className="mt-1 text-xs text-ink-soft">
                    {(selectedFile.size / 1024).toFixed(1)} KB
                  </div>
                </div>
              ) : (
                <div>
                  <span className="text-sm font-semibold text-accent-ink">
                    Bấm để chọn tệp
                  </span>{" "}
                  <span className="text-xs text-ink-soft">hoặc kéo thả vào đây</span>
                  <div className="mt-2 text-[11px] text-ink-mute">
                    TXT, MD, MARKDOWN, HTML, PDF, CSV, XLSX (Tối đa 50 MB, từ chối tệp rỗng)
                  </div>
                </div>
              )}
            </label>
          </div>

          {showExtMismatch && (
            <div className="rounded-lg border border-status-high/30 bg-status-high/10 p-3 text-xs text-status-high">
              Lưu ý: Tệp mới ({selectedExt}) khác đuôi với tài liệu gốc ({lockedExt}). Hệ thống sẽ xử lý nội dung theo định dạng {lockedExt} của tài liệu gốc.
            </div>
          )}

          <div>
            <label htmlFor="document-custom-id" className="mb-1 flex items-center gap-2 text-xs font-semibold text-ink-soft">
              {isReplaceMode ? (
                <>
                  <span>Mã tài liệu đích</span>
                  <span className="rounded border border-edgeHair bg-surface-subtle px-1.5 py-0.5 text-[10px] font-medium text-ink-mute">
                    Đã khóa
                  </span>
                </>
              ) : (
                <span>Mã tài liệu / Đường dẫn lưu trữ (tùy chọn)</span>
              )}
            </label>
            {isReplaceMode ? (
              <input
                id="document-custom-id"
                type="text"
                value={lockedDocId!}
                readOnly
                disabled
                className="w-full cursor-not-allowed rounded-lg border border-edgeHair bg-surface-subtle px-3 py-2 font-mono text-[13px] text-ink-soft"
              />
            ) : (
              <input
                id="document-custom-id"
                type="text"
                value={customDocId}
                onChange={(e) => setCustomDocId(e.target.value)}
                placeholder="VD: policy/chinh-sach-doi-tra.md hoặc faq/giao-hang.txt"
                className="w-full rounded-lg border border-edgeHair bg-surface px-3 py-2 text-[13px] text-ink placeholder:text-ink-mute motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 hover:border-edgeStrong focus-visible:outline-none focus-visible:border-accent focus-visible:ring-2 focus-visible:ring-accent/30"
              />
            )}
          </div>

          <div className="space-y-1 rounded-lg border border-edgeHair bg-surface-subtle p-3 text-xs text-ink-soft">
            <div>
              <span className="font-semibold">Workspace:</span> {workspaceId}
            </div>
            <div>
              <span className="font-semibold">Chủ doanh nghiệp:</span>{" "}
              {ownerUsername}
            </div>
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="ghost" onClick={onClose} disabled={loading}>
              Hủy
            </Button>
            <Button type="submit" disabled={!selectedFile || loading}>
              {loading
                ? "Đang tải lên..."
                : isReplaceMode
                ? "Cập nhật phiên bản mới"
                : "Tải lên & Khởi tạo Index"}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
