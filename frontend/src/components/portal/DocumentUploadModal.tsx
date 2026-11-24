"use client";

import React, { useState } from "react";
import { Button } from "@/components/ui/Button";
import { portalKbService } from "@/services/portalKbService";
import { OperationHandle } from "@/types/portal";

const SUPPORTED_EXTS = [".txt", ".md", ".markdown", ".html", ".pdf", ".csv", ".xlsx"];

interface DocumentUploadModalProps {
  isOpen: boolean;
  onClose: () => void;
  workspaceId: string;
  actor: string;
  onUploadSuccess: (handle: OperationHandle) => void;
}

export function DocumentUploadModal({
  isOpen,
  onClose,
  workspaceId,
  actor,
  onUploadSuccess,
}: DocumentUploadModalProps) {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [customDocId, setCustomDocId] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  if (!isOpen) return null;

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    setError(null);
    setSuccess(null);
    if (!e.target.files || e.target.files.length === 0) {
      setSelectedFile(null);
      return;
    }

    const file = e.target.files[0];

    // Check size 0 bytes
    if (file.size === 0) {
      setError("Tệp rỗng (0 bytes). Hệ thống từ chối tệp rỗng theo BizCare §2.2.c.");
      setSelectedFile(null);
      return;
    }

    // Check extension without regex
    const name = file.name.toLowerCase();
    const lastDotIndex = name.lastIndexOf(".");
    const ext = lastDotIndex !== -1 ? name.slice(lastDotIndex) : "";

    if (!SUPPORTED_EXTS.includes(ext)) {
      setError(
        `Định dạng tệp '${ext}' không được hỗ trợ. Chỉ chấp nhận 4 nhóm: Plaintext (.txt, .md, .html), PDF (.pdf), Bảng (.csv, .xlsx).`
      );
      setSelectedFile(null);
      return;
    }

    setSelectedFile(file);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile) {
      setError("Vui lòng chọn một tệp tài liệu hợp lệ.");
      return;
    }

    setLoading(true);
    setError(null);
    setSuccess(null);

    try {
      const handle = await portalKbService.uploadDocument(
        workspaceId,
        selectedFile,
        actor,
        customDocId.trim() || undefined
      );

      setSuccess(`Tải lên thành công! Tác vụ xử lý index đã khởi tạo (Mã tác vụ: ${handle.op_id.slice(0, 8)}...).`);
      onUploadSuccess(handle);
      setTimeout(() => {
        onClose();
        setSelectedFile(null);
        setCustomDocId("");
        setSuccess(null);
      }, 1000);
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
          Hỗ trợ 4 nhóm định dạng: Plaintext (.txt, .md, .html), PDF (.pdf), Bảng (.csv, .xlsx).
        </p>

        {error && (
          <div className="mb-4 p-3 bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-900/60 rounded-xl text-xs text-red-600 dark:text-red-400">
            {error}
          </div>
        )}

        {success && (
          <div className="mb-4 p-3 bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-900/60 rounded-xl text-xs text-emerald-600 dark:text-emerald-400">
            {success}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="border-2 border-dashed border-zinc-300 dark:border-zinc-700 rounded-xl p-6 text-center hover:border-blue-500 transition-colors">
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
                    TXT, MD, HTML, PDF, CSV, XLSX (Từ chối tệp rỗng 0 bytes)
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
              <span className="font-semibold">Người tải lên (Actor):</span> {actor}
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
