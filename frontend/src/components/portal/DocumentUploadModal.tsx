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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4">
      <div className="relative w-full max-w-lg bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-2xl shadow-2xl p-6 text-zinc-900 dark:text-zinc-100">
        <button
          onClick={onClose}
          className="absolute top-4 right-4 text-zinc-400 hover:text-zinc-600 dark:hover:text-zinc-200 text-lg font-bold"
        >
          ✕
        </button>

        <h3 className="text-lg font-bold mb-1">Tải Tài liệu Tri thức Mới</h3>
        <p className="text-xs text-zinc-500 mb-4">
          Hỗ trợ 4 nhóm định dạng: Plaintext (.txt, .md, .markdown, .html), PDF
          (.pdf), CSV (.csv), XLSX (.xlsx). Tối đa 50 MB.
        </p>

        {error && (
          <div className="mb-4 p-3 bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-900/60 rounded-xl text-xs text-red-600 dark:text-red-400">
            {error}
          </div>
        )}

        {infoMsg && (
          <div className="mb-4 p-3 bg-blue-50 dark:bg-blue-950/40 border border-blue-200 dark:border-blue-900/60 rounded-xl text-xs text-blue-700 dark:text-blue-300">
            {infoMsg}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div
            onDragOver={handleDragOver}
            onDragLeave={handleDragLeave}
            onDrop={handleDrop}
            className={`border-2 border-dashed rounded-xl p-6 text-center transition-colors ${
              isDragging
                ? "border-blue-500 bg-blue-50/50 dark:bg-blue-950/20"
                : "border-zinc-300 dark:border-zinc-700 hover:border-blue-500"
            }`}
          >
            <input
              type="file"
              id="file-upload"
              accept=".txt,.md,.markdown,.html,.pdf,.csv,.xlsx"
              onChange={handleFileChange}
              className="hidden"
            />
            <label htmlFor="file-upload" className="cursor-pointer block">
              <div className="text-3xl mb-2">📁</div>
              {selectedFile ? (
                <div>
                  <div className="font-semibold text-blue-600 dark:text-blue-400 text-sm">
                    {selectedFile.name}
                  </div>
                  <div className="text-xs text-zinc-500 mt-1">
                    {(selectedFile.size / 1024).toFixed(1)} KB
                  </div>
                </div>
              ) : (
                <div>
                  <span className="text-sm font-semibold text-blue-600 dark:text-blue-400">
                    Bấm để chọn tệp
                  </span>{" "}
                  <span className="text-xs text-zinc-500">hoặc kéo thả vào đây</span>
                  <div className="text-[11px] text-zinc-400 mt-2">
                    TXT, MD, MARKDOWN, HTML, PDF, CSV, XLSX (Tối đa 50 MB, từ chối tệp rỗng)
                  </div>
                </div>
              )}
            </label>
          </div>

          <div>
            <label className="block text-xs font-semibold mb-1 text-zinc-600 dark:text-zinc-400">
              Mã tài liệu / Đường dẫn lưu trữ (tùy chọn)
            </label>
            <input
              type="text"
              value={customDocId}
              onChange={(e) => setCustomDocId(e.target.value)}
              placeholder="VD: policy/chinh-sach-doi-tra.md hoặc faq/giao-hang.txt"
              className="w-full px-3 py-2 text-xs rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
          </div>

          <div className="bg-zinc-50 dark:bg-zinc-800/40 p-3 rounded-xl text-xs space-y-1 text-zinc-600 dark:text-zinc-400">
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
