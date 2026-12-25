import {
  DocumentError,
  IndexDocumentEntry,
  OperationErrorCode,
  OperationEvent,
  OperationHandle,
  OperationKind,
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

export function getStageCountForKind(kind?: OperationKind | string | null): number {
  const upper = (kind || "").trim().toUpperCase();
  if (upper === "RETRACT" || upper === "DELETE") {
    return 2;
  }
  if (upper === "INGEST" || upper === "INDEX" || upper === "ROLLBACK") {
    return 5;
  }
  return 2;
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
    stage_count: getStageCountForKind(handle.kind),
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
    has_error?: boolean;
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
      stageIndex: latestOp.stage_index,
      stageCount: latestOp.stage_count,
      progress: latestOp.progress ?? null,
      operationKind: latestOp.kind,
    };
  }

  if (latestOp && opStatus === "RUNNING") {
    return {
      status: "indexing",
      stage: latestOp.stage,
      stageIndex: latestOp.stage_index,
      stageCount: latestOp.stage_count,
      progress: latestOp.progress ?? null,
      operationKind: latestOp.kind,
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
      stageIndex: latestOp.stage_index,
      stageCount: latestOp.stage_count,
      operationKind: latestOp.kind,
      errorCode: latestOp.error?.code ?? null,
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

  if (
    doc.has_error &&
    docState !== "ACTIVE" &&
    docState !== "DELETED" &&
    docState !== "RETRACTED"
  ) {
    return {
      status: "failed",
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

export function formatOperationActionLabel(kind?: OperationKind | string | null): string {
  const upper = (kind || "").trim().toUpperCase();
  if (upper === "DELETE") return "xóa";
  if (upper === "RETRACT") return "thu hồi";
  if (upper === "ROLLBACK") return "khôi phục";
  return "index";
}

export function formatOperationStep(
  stageIndex?: number | null,
  stageCount?: number | null
): string | null {
  if (
    typeof stageIndex !== "number" ||
    typeof stageCount !== "number" ||
    !Number.isFinite(stageIndex) ||
    !Number.isFinite(stageCount) ||
    stageCount <= 0
  ) {
    return null;
  }
  const current = Math.min(Math.max(0, Math.floor(stageIndex)) + 1, Math.floor(stageCount));
  return `Bước ${current}/${Math.floor(stageCount)}`;
}

export function formatChunkProgress(
  progress?: [number, number] | null
): string | null {
  if (!progress || !Array.isArray(progress) || progress.length < 2) {
    return null;
  }
  const [rawCurrent, rawTotal] = progress;
  if (
    typeof rawCurrent !== "number" ||
    typeof rawTotal !== "number" ||
    !Number.isFinite(rawCurrent) ||
    !Number.isFinite(rawTotal) ||
    rawTotal <= 0
  ) {
    return null;
  }
  const total = Math.floor(rawTotal);
  const current = Math.min(Math.max(0, Math.floor(rawCurrent)), total);
  return `${current}/${total} đoạn`;
}

export function getOperationProgressPercent(
  stageIndex?: number | null,
  stageCount?: number | null,
  progress?: [number, number] | null
): number | null {
  if (
    progress &&
    Array.isArray(progress) &&
    progress.length >= 2 &&
    typeof progress[0] === "number" &&
    typeof progress[1] === "number" &&
    progress[1] > 0
  ) {
    return Math.round(Math.min(1, Math.max(0, progress[0] / progress[1])) * 100);
  }
  if (
    typeof stageIndex === "number" &&
    typeof stageCount === "number" &&
    stageCount > 0
  ) {
    const step = Math.min(Math.max(0, Math.floor(stageIndex)) + 1, Math.floor(stageCount));
    return Math.round((step / Math.floor(stageCount)) * 100);
  }
  return null;
}

const ERROR_CODE_LABELS: Record<OperationErrorCode, string> = {
  INVALID_PATH: "Đường dẫn không hợp lệ",
  INVALID_WORKSPACE: "Không gian không hợp lệ",
  UNSUPPORTED_TYPE: "Định dạng không hỗ trợ",
  PARSE_FAILED: "Lỗi đọc nội dung",
  ZERO_CHUNKS: "Không tách được đoạn nội dung",
  EMBED_REJECTED: "Từ chối tạo vector",
  EMBED_DIM_MISMATCH: "Sai số chiều vector",
  S3_WRITE_FAILED: "Lỗi ghi lưu trữ",
  INDEX_FAILED: "Lỗi ghi chỉ mục tìm kiếm",
  QUEUE_FULL: "Hàng đợi xử lý đang đầy",
  STATE_CONFLICT: "Xung đột trạng thái tài liệu",
  NOT_FOUND: "Không tìm thấy tài liệu",
  INTERNAL: "Lỗi hệ thống nội bộ",
};

export function formatOperationErrorCode(code?: string | null): string | null {
  if (!code || !code.trim()) return null;
  const upper = code.trim().toUpperCase() as OperationErrorCode;
  return ERROR_CODE_LABELS[upper] ?? code.trim();
}

export function formatOperationProgressSummary(info: {
  stage?: string | null;
  stageIndex?: number | null;
  stageCount?: number | null;
  progress?: [number, number] | null;
}): string {
  const parts: string[] = [];
  const stepText = formatOperationStep(info.stageIndex, info.stageCount);
  if (stepText) parts.push(stepText);
  const stageLabel = formatPortalStageLabel(info.stage);
  if (stageLabel) parts.push(stageLabel);
  const chunkText = formatChunkProgress(info.progress);
  if (chunkText) parts.push(chunkText);
  return parts.join(" · ");
}

export type OperationBannerTone = "info" | "success" | "warning" | "error";

export interface OperationBannerState {
  tone: OperationBannerTone;
  message: string;
}

export function formatActiveOperationsBanner(
  activeEvents: OperationEvent[],
  latestEvent?: OperationEvent | null
): OperationBannerState | null {
  const active = activeEvents.filter((ev) => isActiveOperationStatus(ev.status));
  if (active.length === 0) return null;

  if (active.length === 1) {
    const ev = active[0];
    const status = (ev.status || "").toUpperCase();
    const actionLabel = formatOperationActionLabel(ev.kind);
    const detail = formatOperationProgressSummary({
      stage: ev.stage,
      stageIndex: ev.stage_index,
      stageCount: ev.stage_count,
      progress: ev.progress,
    });
    const prefix = status === "QUEUED" ? `Đang chờ ${actionLabel}` : `Đang ${actionLabel}`;
    return {
      tone: "info",
      message: `${prefix} '${ev.doc_id}'${detail ? ` (${detail})` : ""}...`,
    };
  }

  const runningCount = active.filter(
    (ev) => (ev.status || "").toUpperCase() === "RUNNING"
  ).length;
  const queuedCount = active.length - runningCount;

  const breakdownParts: string[] = [];
  if (runningCount > 0) breakdownParts.push(`${runningCount} đang chạy`);
  if (queuedCount > 0) breakdownParts.push(`${queuedCount} đang chờ`);

  const focusEv =
    (latestEvent && isActiveOperationStatus(latestEvent.status) ? latestEvent : null) ??
    active.find((ev) => (ev.status || "").toUpperCase() === "RUNNING") ??
    active[0];

  const focusDetail = formatOperationProgressSummary({
    stage: focusEv.stage,
    stageIndex: focusEv.stage_index,
    stageCount: focusEv.stage_count,
    progress: focusEv.progress,
  });

  const breakdownSuffix =
    breakdownParts.length > 0 ? ` (${breakdownParts.join(", ")})` : "";
  const focusSuffix = focusEv.doc_id
    ? ` · gần nhất: '${focusEv.doc_id}'${focusDetail ? ` (${focusDetail})` : ""}`
    : "";

  return {
    tone: "info",
    message: `Đang xử lý ${active.length} tác vụ${breakdownSuffix}${focusSuffix}`,
  };
}

export function formatTerminalOperationBanner(
  ev: OperationEvent,
  remainingActiveCount: number = 0
): OperationBannerState {
  const shortId = ev.op_id.slice(0, 8);
  const status = (ev.status || "").toUpperCase();
  const docLabel = ev.doc_id || shortId;
  const actionLabel = formatOperationActionLabel(ev.kind);
  const actionTitle = actionLabel.charAt(0).toUpperCase() + actionLabel.slice(1);
  const remainingSuffix =
    remainingActiveCount > 0
      ? ` (còn ${remainingActiveCount} tác vụ đang xử lý)`
      : "";

  if (status === "SUCCEEDED") {
    const versionSuffix = ev.version ? ` (v${ev.version})` : "";
    return {
      tone: "success",
      message: `Hoàn tất tác vụ ${shortId}: tài liệu '${docLabel}' đã ${actionLabel} thành công${versionSuffix}.${remainingSuffix}`,
    };
  }

  if (status === "UNCHANGED") {
    const versionSuffix = ev.version ? ` (v${ev.version})` : "";
    return {
      tone: "warning",
      message: `Tài liệu '${docLabel}' trùng nội dung với phiên bản hiện tại${versionSuffix} — hệ thống giữ nguyên và không index lại.${remainingSuffix}`,
    };
  }

  if (status === "FAILED") {
    const stageLabel = ev.failed_stage
      ? formatPortalStageLabel(ev.failed_stage) || ev.failed_stage
      : "";
    const stagePart = stageLabel ? ` tại bước ${stageLabel}` : "";
    const codePart = ev.error?.code ? ` [${ev.error.code}]` : "";
    const reason =
      ev.error?.message ||
      formatOperationErrorCode(ev.error?.code) ||
      "Không rõ nguyên nhân";
    return {
      tone: "error",
      message: `${actionTitle} tài liệu '${docLabel}' thất bại${stagePart}${codePart}: ${reason}${remainingSuffix}`,
    };
  }

  if (status === "SKIPPED") {
    const reason = ev.error?.message || ev.stage;
    return {
      tone: "warning",
      message: `Tác vụ ${shortId} cho '${docLabel}' đã được bỏ qua (${reason}).${remainingSuffix}`,
    };
  }

  return {
    tone: "warning",
    message: `Tác vụ ${shortId} cho '${docLabel}' đã bị hủy.${remainingSuffix}`,
  };
}

export function applyOperationEventToDocuments(
  documents: IndexDocumentEntry[],
  ev: OperationEvent,
  existingOp?: OperationEvent | null
): IndexDocumentEntry[] {
  if (existingOp && !isNewerOperationEvent(ev, existingOp)) {
    return documents;
  }

  const entry = ev.document_entry ?? null;
  const targetDocId = entry?.doc_id || ev.doc_id;
  if (!targetDocId) {
    return documents;
  }

  if (entry) {
    const normalizedEntry: IndexDocumentEntry = {
      doc_id: targetDocId,
      doc_key: entry.doc_key,
      state: entry.state,
      active_version:
        (entry.state || "").toUpperCase() === "DELETED" ? 0 : entry.active_version,
      latest_version: entry.latest_version,
      updated_at: entry.updated_at,
      source_url: entry.source_url ?? null,
      show_quote: entry.show_quote ?? true,
      has_error: entry.has_error ?? false,
    };

    const idx = documents.findIndex((doc) => doc.doc_id === targetDocId);
    if (idx < 0) {
      return [...documents, normalizedEntry];
    }

    const existing = documents[idx];
    if (
      existing.doc_key === normalizedEntry.doc_key &&
      existing.state === normalizedEntry.state &&
      existing.active_version === normalizedEntry.active_version &&
      existing.latest_version === normalizedEntry.latest_version &&
      existing.updated_at === normalizedEntry.updated_at &&
      (existing.source_url ?? null) === normalizedEntry.source_url &&
      (existing.show_quote ?? true) === normalizedEntry.show_quote &&
      (existing.has_error ?? false) === normalizedEntry.has_error
    ) {
      return documents;
    }

    const updated = [...documents];
    updated[idx] = {
      ...existing,
      ...normalizedEntry,
    };
    return updated;
  }

  if (!ev.doc_state && ev.version == null) {
    return documents;
  }

  const idx = documents.findIndex((doc) => doc.doc_id === targetDocId);
  if (idx < 0) {
    return documents;
  }

  const existing = documents[idx];
  const nextState = ev.doc_state ? ev.doc_state : existing.state;
  const upperNextState = (nextState || "").toUpperCase();
  const nextLatestVersion =
    typeof ev.version === "number" && ev.version > 0
      ? Math.max(existing.latest_version, ev.version)
      : existing.latest_version;
  let nextActiveVersion = existing.active_version;
  if (upperNextState === "ACTIVE" && typeof ev.version === "number" && ev.version > 0) {
    nextActiveVersion = ev.version;
  } else if (upperNextState === "DELETED") {
    nextActiveVersion = 0;
  }
  const nextUpdatedAt = ev.at || existing.updated_at;
  const upperOpStatus = (ev.status || "").toUpperCase();
  let nextHasError = existing.has_error;
  if (upperOpStatus === "FAILED") {
    nextHasError = true;
  } else if (
    upperOpStatus === "SUCCEEDED" &&
    (upperNextState === "ACTIVE" || upperNextState === "RETRACTED" || upperNextState === "DELETED")
  ) {
    nextHasError = false;
  }

  if (
    nextState === existing.state &&
    nextLatestVersion === existing.latest_version &&
    nextActiveVersion === existing.active_version &&
    nextUpdatedAt === existing.updated_at &&
    nextHasError === existing.has_error
  ) {
    return documents;
  }

  const updated = [...documents];
  updated[idx] = {
    ...existing,
    state: nextState,
    latest_version: nextLatestVersion,
    active_version: nextActiveVersion,
    updated_at: nextUpdatedAt,
    has_error: nextHasError,
  };
  return updated;
}
