"use client";

import { FolderUp, X } from "lucide-react";
import React, { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { ModalDialog } from "@/components/ui/ModalDialog";
import { portalKbService } from "@/services/portalKbService";
import { OperationHandle } from "@/types/portal";
import {
  isSupportedUploadFile,
  MAX_UPLOAD_SIZE_BYTES,
} from "@/components/portal/portalStatus";

interface DirectoryIngestModalProps {
  isOpen: boolean;
  onClose: () => void;
  workspaceId: string;
  ownerUsername: string;
  onFileUploaded: (handle: OperationHandle, relativePath: string) => void;
}

interface PickedFile {
  file: File;
  /** Path relative to the dropped/selected folder root. */
  path: string;
}

type WebkitFile = File & { webkitRelativePath?: string };

export const DIRECTORY_UPLOAD_CONCURRENCY = 4;

function isSupported(file: File): boolean {
  return isSupportedUploadFile(file.name) && file.size > 0 && file.size <= MAX_UPLOAD_SIZE_BYTES;
}

async function readFileEntry(entry: FileSystemFileEntry): Promise<File | null> {
  return new Promise((resolve) => entry.file(resolve, () => resolve(null)));
}

async function walkEntry(entry: FileSystemEntry, prefix: string, out: PickedFile[]): Promise<void> {
  if (entry.isFile) {
    const file = await readFileEntry(entry as FileSystemFileEntry);
    if (file) out.push({ file, path: `${prefix}${file.name}` });
    return;
  }
  if (entry.isDirectory) {
    const reader = (entry as FileSystemDirectoryEntry).createReader();
    const children = await new Promise<FileSystemEntry[]>((resolve) => {
      const all: FileSystemEntry[] = [];
      const readBatch = () =>
        reader.readEntries((batch) => {
          if (batch.length === 0) {
            resolve(all);
            return;
          }
          all.push(...batch);
          readBatch();
        }, () => resolve(all));
      readBatch();
    });
    for (const child of children) {
      await walkEntry(child, `${prefix}${entry.name}/`, out);
    }
  }
}

async function filesFromDrop(dataTransfer: DataTransfer): Promise<PickedFile[]> {
  const items = Array.from(dataTransfer.items || []);
  const entries = items
    .map((item) => (item.webkitGetAsEntry ? item.webkitGetAsEntry() : null))
    .filter((entry): entry is FileSystemEntry => Boolean(entry));

  if (entries.length === 0) {
    return Array.from(dataTransfer.files).map((file) => ({ file, path: file.name }));
  }

  const out: PickedFile[] = [];
  for (const entry of entries) {
    if (entry.isDirectory) {
      const nested: PickedFile[] = [];
      await walkEntry(entry, "", nested);
      // Drop the selected folder name itself; keep paths relative to it.
      for (const picked of nested) {
        const rel = picked.path.split("/").slice(1).join("/") || picked.file.name;
        out.push({ file: picked.file, path: rel });
      }
    } else {
      await walkEntry(entry, "", out);
    }
  }
  return out;
}

export function DirectoryIngestModal(props: DirectoryIngestModalProps) {
  if (!props.isOpen) return null;
  return <DirectoryIngestModalContent {...props} />;
}

function DirectoryIngestModalContent({
  isOpen,
  onClose,
  workspaceId,
  ownerUsername,
  onFileUploaded,
}: DirectoryIngestModalProps) {
  const [files, setFiles] = useState<PickedFile[]>([]);
  const [skipped, setSkipped] = useState(0);
  const [sourceUrl, setSourceUrl] = useState("");
  const [showQuote, setShowQuote] = useState(true);
  const [isDragging, setIsDragging] = useState(false);
  const [loading, setLoading] = useState(false);
  const [completed, setCompleted] = useState(0);
  const [errors, setErrors] = useState<string[]>([]);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const folderInputRef = useRef<HTMLInputElement>(null);
  const closeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    // React does not type the non-standard directory attributes.
    const el = folderInputRef.current;
    if (el) {
      el.setAttribute("webkitdirectory", "");
      el.setAttribute("directory", "");
    }
  }, []);

  useEffect(() => {
    return () => {
      if (closeTimerRef.current !== null) {
        clearTimeout(closeTimerRef.current);
        closeTimerRef.current = null;
      }
    };
  }, []);

  const accept = (picked: PickedFile[]) => {
    const supported = picked.filter((p) => isSupported(p.file));
    setSkipped(picked.length - supported.length);
    setFiles(supported);
    setErrors([]);
    setInfoMsg(null);
  };

  const handleDrop = async (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDragging(false);
    if (loading) return;
    try {
      accept(await filesFromDrop(e.dataTransfer));
    } catch {
      setErrors(["Không đọc được nội dung thư mục vừa kéo thả."]);
    }
  };

  const handleFolderInput = (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(e.target.files || []).map((file) => {
      const rel = (file as WebkitFile).webkitRelativePath || file.name;
      // Drop the selected folder name, keep paths relative to it.
      const path = rel.split("/").slice(1).join("/") || file.name;
      return { file, path };
    });
    accept(picked);
    e.target.value = "";
  };

  const handleUpload = async () => {
    if (files.length === 0) return;

    const trimmedSourceUrl = sourceUrl.trim();
    if (trimmedSourceUrl.length > 0 && !/^https?:\/\/\S+$/i.test(trimmedSourceUrl)) {
      setErrors([
        "URL tài liệu phải bắt đầu bằng http:// hoặc https:// và không chứa khoảng trắng.",
      ]);
      setInfoMsg(null);
      return;
    }

    setLoading(true);
    setErrors([]);
    setInfoMsg(null);
    setCompleted(0);
    const failedSlots: Array<string | null> = new Array(files.length).fill(null);
    let nextIndex = 0;

    const runWorker = async () => {
      while (true) {
        const currentIndex = nextIndex;
        if (currentIndex >= files.length) {
          return;
        }
        nextIndex += 1;
        const picked = files[currentIndex];
        try {
          const handle = await portalKbService.uploadDocument(
            workspaceId,
            picked.file,
            picked.path,
            trimmedSourceUrl || undefined,
            showQuote
          );
          onFileUploaded(handle, picked.path);
          setCompleted((n) => n + 1);
        } catch (err: unknown) {
          failedSlots[currentIndex] =
            `${picked.path}: ${err instanceof Error ? err.message : "tải lên thất bại"}`;
        }
      }
    };

    const workerCount = Math.min(DIRECTORY_UPLOAD_CONCURRENCY, files.length);
    await Promise.all(Array.from({ length: workerCount }, () => runWorker()));
    const failed = failedSlots.filter((msg): msg is string => msg !== null);

    setLoading(false);
    if (failed.length > 0) {
      setErrors(failed);
      setInfoMsg(`Đã gửi ${files.length - failed.length}/${files.length} tệp.`);
      return;
    }

    setInfoMsg(`Đã gửi toàn bộ ${files.length} tệp. Hệ thống đang kiểm tra và index.`);
    closeTimerRef.current = setTimeout(() => {
      closeTimerRef.current = null;
      setSourceUrl("");
      setShowQuote(true);
      onClose();
    }, 1000);
  };

  const totalSize = files.reduce((sum, p) => sum + p.file.size, 0);
  const progressPct = files.length > 0 ? Math.round((completed / files.length) * 100) : 0;

  return (
    <ModalDialog isOpen={isOpen} onClose={onClose} disableDismiss={loading}>
      {({ titleId }) => (
        <>
          <button
            type="button"
            onClick={onClose}
            disabled={loading}
            aria-label="Đóng"
            className="absolute right-4 top-4 cursor-pointer rounded-lg p-1 text-ink-mute motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle hover:text-ink bizcare-focus disabled:cursor-not-allowed disabled:opacity-50"
          >
            <X className="h-4 w-4" strokeWidth={2} aria-hidden="true" />
          </button>

          <h2 id={titleId} className="mb-1 pr-8 text-[15px] font-semibold tracking-tight text-ink">
            Tải thư mục tài liệu
          </h2>
        <p className="mb-4 text-xs text-ink-soft">
          Kéo thả một thư mục (hoặc bấm để chọn) từ máy của bạn. Đường dẫn tương
          đối trong thư mục được giữ nguyên. Hỗ trợ 4 nhóm: Plaintext, PDF, CSV,
          XLSX; tối đa 50 MB mỗi tệp.
        </p>

        <div aria-live="polite" aria-atomic="true">
          {errors.length > 0 && (
            <div className="mb-4 max-h-32 overflow-y-auto rounded-lg border border-status-urgent/30 bg-status-urgent/[0.08] p-3 text-xs text-status-urgent">
              {errors.slice(0, 6).map((e) => (
                <div key={e}>{e}</div>
              ))}
              {errors.length > 6 && <div>… và {errors.length - 6} lỗi khác</div>}
            </div>
          )}

          {infoMsg && (
            <div className="mb-4 rounded-lg border border-status-success/30 bg-status-success/10 p-3 text-xs text-status-success">
              {infoMsg}
            </div>
          )}
        </div>

        <div
          onDragOver={(e) => {
            e.preventDefault();
            if (!loading) setIsDragging(true);
          }}
          onDragLeave={(e) => {
            e.preventDefault();
            setIsDragging(false);
          }}
          onDrop={handleDrop}
          className={`rounded-xl border-2 border-dashed p-6 text-center motion-safe:transition-[border-color,background-color] motion-safe:duration-150 ${
            isDragging
              ? "border-accent bg-accent-soft"
              : "border-edgeHair bg-surface-subtle/60 hover:border-accent/50"
          }`}
        >
          <input
            ref={folderInputRef}
            type="file"
            multiple
            accept=".txt,.md,.markdown,.html,.pdf,.csv,.xlsx"
            onChange={handleFolderInput}
            className="hidden"
          />
          <button
            type="button"
            onClick={() => folderInputRef.current?.click()}
            disabled={loading}
            className="block w-full cursor-pointer disabled:cursor-not-allowed"
          >
            <FolderUp className="mx-auto mb-2 h-8 w-8 text-accent-ink" strokeWidth={1.6} aria-hidden="true" />
            <span className="text-sm font-semibold text-accent-ink">
              Kéo thả thư mục vào đây
            </span>
            <span className="mt-1 block text-xs text-ink-soft">
              hoặc bấm để chọn thư mục từ máy
            </span>
            <span className="mt-2 block text-[11px] text-ink-mute">
              TXT, MD, MARKDOWN, HTML, PDF, CSV, XLSX · tối đa 50 MB/tệp
            </span>
          </button>
        </div>

        {files.length > 0 && (
          <div className="mt-4 rounded-lg border border-edgeHair bg-surface-subtle p-3 text-xs text-ink-soft">
            <div className="flex items-center justify-between gap-3">
              <span className="font-semibold text-ink">
                {files.length} tệp hợp lệ · {(totalSize / (1024 * 1024)).toFixed(1)} MB
              </span>
              {skipped > 0 && (
                <span className="text-status-high">{skipped} tệp bị bỏ qua</span>
              )}
            </div>
            <div className="mt-2 max-h-28 space-y-0.5 overflow-y-auto font-mono text-[11px] text-ink-mute">
              {files.slice(0, 20).map((p) => (
                <div key={p.path} className="truncate" title={p.path}>
                  {p.path}
                </div>
              ))}
              {files.length > 20 && <div>… và {files.length - 20} tệp khác</div>}
            </div>
            {loading && (
              <div className="mt-3">
                <div className="mb-1 flex justify-between text-[11px] text-ink-mute">
                  <span>Đang tải lên…</span>
                  <span>
                    {completed}/{files.length}
                  </span>
                </div>
                <div
                  role="progressbar"
                  aria-valuenow={progressPct}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuetext={`${completed}/${files.length}`}
                  aria-label="Tiến độ tải lên tài liệu"
                  className="h-1.5 overflow-hidden rounded-full bg-surface"
                >
                  <div
                    className="h-full rounded-full bg-accent motion-safe:transition-[width] motion-safe:duration-200"
                    style={{ width: `${progressPct}%` }}
                  />
                </div>
              </div>
            )}
          </div>
        )}

        <div className="mt-4 space-y-3">
          <div>
            <label
              htmlFor="directory-source-url"
              className="mb-1 block text-xs font-semibold text-ink-soft"
            >
              URL trang tài liệu công khai (tùy chọn)
            </label>
            <input
              id="directory-source-url"
              type="url"
              value={sourceUrl}
              onChange={(e) => setSourceUrl(e.target.value)}
              disabled={loading}
              placeholder="https://website-cua-ban.vn/tai-lieu"
              className="w-full rounded-lg border border-edgeControl bg-surface px-3 py-2 text-[13px] text-ink placeholder:text-ink-mute motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 hover:border-edgeStrong focus-visible:border-accent bizcare-focus disabled:cursor-not-allowed disabled:opacity-60"
            />
            <p className="mt-1 text-[11px] leading-relaxed text-ink-mute">
              Áp dụng chung cho toàn bộ tệp tải lên trong thư mục. Nếu để trống, trích dẫn hiển thị dạng tài liệu nội bộ.
            </p>
          </div>

          <div className="flex items-start justify-between gap-3 rounded-lg border border-edgeHair bg-surface px-3 py-2.5">
            <label
              htmlFor="directory-show-quote"
              className="cursor-pointer space-y-0.5"
            >
              <div className="text-xs font-semibold text-ink">
                Cho phép xem đoạn trích nguyên văn
              </div>
              <div className="text-[11px] leading-relaxed text-ink-mute">
                Bật mặc định. Tắt để chỉ hiển thị tên/mục tài liệu (và URL nếu có), không gửi nội dung trích dẫn nguyên văn ra khung chat.
              </div>
            </label>
            <input
              id="directory-show-quote"
              type="checkbox"
              checked={showQuote}
              disabled={loading}
              onChange={(e) => setShowQuote(e.target.checked)}
              className="mt-0.5 h-4 w-4 shrink-0 cursor-pointer rounded border-edgeControl accent-accent disabled:cursor-not-allowed disabled:opacity-60"
            />
          </div>
        </div>

        <div className="mt-4 space-y-1 rounded-lg border border-edgeHair bg-surface-subtle p-3 text-xs text-ink-soft">
          <div>
            <span className="font-semibold">Workspace:</span> {workspaceId}
          </div>
          <div>
            <span className="font-semibold">Chủ doanh nghiệp:</span> {ownerUsername}
          </div>
        </div>

        <div className="flex justify-end gap-2 pt-4">
          <Button type="button" variant="ghost" onClick={onClose} disabled={loading}>
            Hủy
          </Button>
          <Button type="button" onClick={handleUpload} disabled={files.length === 0 || loading}>
            {loading
              ? `Đang tải ${completed}/${files.length}...`
              : `Tải lên ${files.length || ""} tệp`}
          </Button>
        </div>
        </>
      )}
    </ModalDialog>
  );
}
