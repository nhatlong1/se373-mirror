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
  onUploadSuccess: (handle: OperationHandle) => void;
}

export function DocumentUploadModal({
  isOpen,
  onClose,
  workspaceId,
  ownerUsername,
  onUploadSuccess,
}: DocumentUploadModalProps) {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [customDocId, setCustomDocId] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const closeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (!isOpen) {
      if (closeTimerRef.current !== null) {
        clearTimeout(closeTimerRef.current);
        closeTimerRef.current = null;
      }
      setError(null);
      setInfoMsg(null);
      setIsDragging(false);
    }
    return () => {
      if (closeTimerRef.current !== null) {
        clearTimeout(closeTimerRef.current);
        closeTimerRef.current = null;
      }
    };
  }, [isOpen]);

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
        "Tệp rỗng (0 bytes). Hệ thống từ chối tệp rỗng theo BizCare §2.2.c."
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

    const trimmedDocId = customDocId.trim();
    if (trimmedDocId.length > 0 && !isSupportedUploadFile(trimmedDocId)) {
      setError(
        "Mã tài liệu tùy chỉnh cần có phần mở rộng hợp lệ (.txt, .md, .markdown, .html, .pdf, .csv, .xlsx)."
      );
      return;
    }

    setLoading(true);
    setError(null);
    setInfoMsg(null);

    try {
      const handle = await portalKbService.uploadDocument(
        workspaceId,
        selectedFile,
        trimmedDocId || undefined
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

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-label="Tải Tài liệu Tri thức Mới"
    >
      <div className="relative w-full max-w-lg rounded-2xl border border-slate-900/[0.08] bg-white/85 p-6 text-slate-900 shadow-glass backdrop-blur-xl motion-safe:animate-popover dark:border-white/[0.08] dark:bg-ink-900/90 dark:text-slate-100">
        <button
          type="button"
          onClick={onClose}
          aria-label="Đóng"
          className="absolute right-4 top-4 cursor-pointer rounded-lg p-1 text-slate-500 motion-safe:transition-colors motion-safe:duration-150 hover:bg-slate-900/5 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:text-slate-400 dark:hover:bg-white/10 dark:hover:text-slate-200"
        >
          <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className="h-4 w-4">
            <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>

        <h3 className="mb-1 text-lg font-bold">Tải Tài liệu Tri thức Mới</h3>
        <p className="mb-4 text-xs text-slate-600 dark:text-slate-400">
          Hỗ trợ 4 nhóm định dạng: Plaintext (.txt, .md, .markdown, .html), PDF
          (.pdf), CSV (.csv), XLSX (.xlsx). Tối đa 50 MB.
        </p>

        <div aria-live="polite" aria-atomic="true">
          {error && (
            <div className="mb-4 rounded-xl border border-rose-500/25 bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-300">
              {error}
            </div>
          )}

          {infoMsg && (
            <div className="mb-4 rounded-xl border border-indigo-500/25 bg-indigo-500/10 p-3 text-xs text-indigo-700 dark:text-indigo-300">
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
                ? "border-indigo-500 bg-indigo-500/10"
                : "border-slate-300 hover:border-indigo-500/60 dark:border-white/15"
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
                className="mx-auto mb-2 h-8 w-8 text-indigo-500/80 dark:text-indigo-400"
              >
                <path strokeLinecap="round" strokeLinejoin="round" d="M3.75 9.75V6a2.25 2.25 0 012.25-2.25h3.31c.597 0 1.17.237 1.591.659l1.09 1.09c.421.422.994.659 1.59.659h5.169A2.25 2.25 0 0121 8.25v9.75a2.25 2.25 0 01-2.25 2.25H5.25A2.25 2.25 0 013 18V9.75z" />
              </svg>
              {selectedFile ? (
                <div>
                  <div className="text-sm font-semibold text-indigo-600 dark:text-indigo-400">
                    {selectedFile.name}
                  </div>
                  <div className="mt-1 text-xs text-slate-600 dark:text-slate-400">
                    {(selectedFile.size / 1024).toFixed(1)} KB
                  </div>
                </div>
              ) : (
                <div>
                  <span className="text-sm font-semibold text-indigo-600 dark:text-indigo-400">
                    Bấm để chọn tệp
                  </span>{" "}
                  <span className="text-xs text-slate-600 dark:text-slate-400">hoặc kéo thả vào đây</span>
                  <div className="mt-2 text-[11px] text-slate-500 dark:text-slate-400">
                    TXT, MD, MARKDOWN, HTML, PDF, CSV, XLSX (Tối đa 50 MB, từ chối tệp rỗng)
                  </div>
                </div>
              )}
            </label>
          </div>

          <div>
            <label htmlFor="document-custom-id" className="mb-1 block text-xs font-semibold text-slate-600 dark:text-slate-400">
              Mã tài liệu / Đường dẫn lưu trữ (tùy chọn)
            </label>
            <input
              id="document-custom-id"
              type="text"
              value={customDocId}
              onChange={(e) => setCustomDocId(e.target.value)}
              placeholder="VD: policy/chinh-sach-doi-tra.md hoặc faq/giao-hang.txt"
              className="w-full rounded-xl border border-slate-200 bg-white/90 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:border-white/10 dark:bg-ink-850/90 dark:text-slate-100"
            />
          </div>

          <div className="space-y-1 rounded-xl border border-slate-900/[0.06] bg-slate-900/[0.03] p-3 text-xs text-slate-600 dark:border-white/[0.06] dark:bg-white/[0.04] dark:text-slate-400">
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
              {loading ? "Đang tải lên..." : "Tải lên & Khởi tạo Index"}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
