import {
  DocumentError,
  OperationEvent,
  OperationHandle,
  PortalIndexStatus,
  ResolvedPortalStatus,
} from "@/types/portal";

export const SUPPORTED_UPLOAD_EXTENSIONS = [
  ".txt",
  ".md",
  ".markdown",
  ".html",
  ".pdf",
  ".csv",
  ".xlsx",
] as const;

export const EDITABLE_TEXT_EXTENSIONS = [
  ".txt",
  ".md",
  ".markdown",
  ".html",
] as const;

export const MAX_UPLOAD_SIZE_BYTES = 50 * 1024 * 1024; // 50 MiB

const TERMINAL_STATUSES = new Set([
  "SUCCEEDED",
  "FAILED",
  "UNCHANGED",
  "SKIPPED",
  "CANCELLED",
]);

export function getFileExtension(pathOrName: string): string {
  const lower = pathOrName.trim().toLowerCase();
  const lastSlash = Math.max(lower.lastIndexOf("/"), lower.lastIndexOf("\\"));
  const baseName = lastSlash >= 0 ? lower.slice(lastSlash + 1) : lower;
  const lastDot = baseName.lastIndexOf(".");
  return lastDot > 0 ? baseName.slice(lastDot) : "";
}

export function isSupportedUploadFile(pathOrName: string): boolean {
  const ext = getFileExtension(pathOrName);
  return (SUPPORTED_UPLOAD_EXTENSIONS as readonly string[]).includes(ext);
}

export function isEditableTextDoc(docId: string): boolean {
  const ext = getFileExtension(docId);
  return (EDITABLE_TEXT_EXTENSIONS as readonly string[]).includes(ext);
}

export function getFormatGroup(docId: string): {
  label: string;
  group: "plaintext" | "pdf" | "table" | "other";
} {
  const ext = getFileExtension(docId);
  if ((EDITABLE_TEXT_EXTENSIONS as readonly string[]).includes(ext)) {
    return { label: "Plaintext", group: "plaintext" };
  }
  if (ext === ".pdf") {
    return { label: "PDF", group: "pdf" };
  }
  if (ext === ".csv" || ext === ".xlsx") {
    return { label: "Bảng", group: "table" };
  }
  return { label: "Khác", group: "other" };
}

export function isTerminalOperationStatus(status: string): boolean {
  return TERMINAL_STATUSES.has((status || "").toUpperCase());
}

export function isActiveOperationStatus(status: string): boolean {
  const upper = (status || "").toUpperCase();
  return upper === "QUEUED" || upper === "RUNNING";
}

export function isNewerOperationEvent(
  candidate: OperationEvent,
  existing?: OperationEvent | null
): boolean {
  if (!existing) return true;
  if (candidate.op_id === existing.op_id) {
    return candidate.seq >= existing.seq;
  }
  const candTime = Date.parse(candidate.at);
  const existTime = Date.parse(existing.at);
  if (!Number.isNaN(candTime) && !Number.isNaN(existTime)) {
    if (candTime !== existTime) {
      return candTime > existTime;
    }
  }
  return true;
}

export function createInitialQueuedEvent(
  handle: OperationHandle
): OperationEvent {
  return {
    op_id: handle.op_id,
    parent_id: handle.parent_id ?? null,
    kind: handle.kind,
    workspace_id: handle.workspace_id,
    doc_id: handle.doc_id,
    seq: 0,
    at: handle.submitted_at,
    status: "QUEUED",
    stage: "ACCEPTED",
    stage_index: 0,
    stage_count: 5,
    progress: null,
    failed_stage: null,
    error: null,
    doc_state: null,
    version: null,
  };
}

function isOpAtOrAfterDocUpdate(opAt?: string, docUpdatedAt?: string): boolean {
  if (!opAt || !docUpdatedAt) return true;
  const opMs = Date.parse(opAt);
  const docMs = Date.parse(docUpdatedAt);
  if (Number.isNaN(opMs) || Number.isNaN(docMs)) return true;
  // Allow small clock/serialization skew (1s) when op finishes right after manifest update
  return opMs + 1000 >= docMs;
}

export function resolveDocumentPortalStatus(
  doc: {
    state: string;
    updated_at?: string;
    last_error?: DocumentError | null;
  },
  latestOp?: OperationEvent | null,
  fallbackError?: DocumentError | null
): ResolvedPortalStatus {
  const docState = (doc.state || "").toUpperCase();
  const opStatus = (latestOp?.status || "").toUpperCase();
  const effectiveError = doc.last_error ?? fallbackError ?? null;

  if (latestOp && opStatus === "QUEUED") {
    return {
      status: "pending",
      stage: latestOp.stage,
    };
  }

  if (latestOp && opStatus === "RUNNING") {
    return {
      status: "indexing",
      stage: latestOp.stage,
    };
  }

  if (
    latestOp &&
    opStatus === "FAILED" &&
    (docState !== "ACTIVE" ||
      isOpAtOrAfterDocUpdate(latestOp.at, doc.updated_at))
  ) {
    return {
      status: "failed",
      stage: latestOp.failed_stage || latestOp.stage,
      errorReason:
        latestOp.error?.message ||
        effectiveError?.message ||
        "Index tài liệu thất bại",
      errorStage: latestOp.failed_stage || effectiveError?.stage || latestOp.stage,
      errorAt: latestOp.at || effectiveError?.at || null,
    };
  }

  if (
    effectiveError &&
    docState !== "ACTIVE" &&
    docState !== "DELETED" &&
    docState !== "RETRACTED"
  ) {
    return {
      status: "failed",
      errorReason: effectiveError.message,
      errorStage: effectiveError.stage,
      errorAt: effectiveError.at,
    };
  }

  if (docState === "ACTIVE") return { status: "indexed" };
  if (docState === "RETRACTED") return { status: "retracted" };
  if (docState === "DELETED") return { status: "deleted" };
  if (docState === "STORED") return { status: "pending" };
  return { status: "pending" };
}

export function formatPortalStageLabel(stage?: string | null): string {
  const upper = (stage || "").toUpperCase();
  if (upper === "ACCEPTED") return "Tiếp nhận";
  if (upper === "PARSED") return "Đọc & tách đoạn";
  if (upper === "EMBEDDED") return "Tạo vector";
  if (upper === "STORED") return "Lưu trữ";
  if (upper === "ACTIVE") return "Kích hoạt";
  if (upper === "RETRACTED") return "Thu hồi";
  if (upper === "DELETED") return "Đã xóa";
  return stage || "";
}

export function formatPortalStatusLabel(status: PortalIndexStatus): string {
  if (status === "indexed") return "Đã index";
  if (status === "indexing") return "Đang index";
  if (status === "pending") return "Chờ index";
  if (status === "failed") return "Lỗi index";
  if (status === "retracted") return "Đã thu hồi";
  if (status === "deleted") return "Đã xóa";
  return status;
}
