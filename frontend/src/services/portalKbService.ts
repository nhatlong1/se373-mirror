import { ENV } from "@/config/env";
import { buildAuthHeaders, parseApiError } from "./apiClient";
import { subscribeSseStream } from "./sseClient";
import { isTerminalOperationStatus } from "@/components/portal/portalStatus";
import { SseHttpError } from "@/utils/managedSse";
import {
  AuditEvent,
  DirectoryIndex,
  DocumentError,
  DocumentErrorsBatchResponse,
  DocumentManifest,
  DocumentMetadata,
  KnowledgeQueryRequest,
  KnowledgeQueryResult,
  OperationHandle,
  OperationEvent,
  OperationsStatusBatchResponse,
  ReconcileResponse,
} from "@/types/portal";

export const MAX_DOCUMENT_ERRORS_BATCH_SIZE = 50;
export const MAX_OPERATIONS_STATUS_BATCH_SIZE = 50;

function encodeDocPath(docId: string): string {
  const trimmed = docId.startsWith("/") ? docId.slice(1) : docId;
  return trimmed
    .split("/")
    .filter((seg) => seg.length > 0)
    .map((seg) => encodeURIComponent(seg))
    .join("/");
}

async function parseKbError(response: Response, fallback: string): Promise<string> {
  if (response.status === 413) {
    return parseApiError(
      response,
      "Kích thước tệp vượt quá giới hạn tối đa (50 MB)"
    );
  }
  if (response.status === 429) {
    return parseApiError(
      response,
      "Hàng đợi xử lý tài liệu đang đầy, vui lòng thử lại sau ít giây"
    );
  }
  return parseApiError(response, fallback);
}

export { extractSseDataPayloads } from "./sseClient";

export interface SubscribeEventsOptions {
  signal?: AbortSignal;
  onOpen?: () => void;
  onError?: (err: unknown) => void;
}

export interface WaitForOperationOptions {
  timeoutMs?: number;
  pollIntervalMs?: number;
  signal?: AbortSignal;
  onEvent?: (event: OperationEvent) => void;
}

async function streamSseEvents(
  url: string,
  workspaceId: string,
  onEvent: (event: OperationEvent) => void,
  options: SubscribeEventsOptions = {}
): Promise<void> {
  const { signal, onOpen, onError } = options;

  await subscribeSseStream({
    url,
    headers: buildAuthHeaders(workspaceId, {
      extraHeaders: {
        Accept: "text/event-stream",
      },
    }),
    signal,
    onOpen,
    onError,
    buildHttpError: async (response) =>
      new SseHttpError(
        await parseKbError(response, "Không thể kết nối luồng sự kiện index"),
        response.status
      ),
    onFrame: (frame) => {
      try {
        const parsed = JSON.parse(frame.data) as OperationEvent;
        if (parsed && typeof parsed.op_id === "string") {
          onEvent(parsed);
        }
      } catch {
        // Skip malformed SSE payload chunk
      }
    },
  });
}

function sleepWithSignal(ms: number, signal?: AbortSignal): Promise<void> {
  if (ms <= 0) return Promise.resolve();
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

export const portalKbService = {
  async listDocuments(
    workspaceId: string,
    options?: { signal?: AbortSignal }
  ): Promise<DirectoryIndex> {
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents`;
    const response = await fetch(url, {
      headers: buildAuthHeaders(workspaceId),
      signal: options?.signal,
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Không thể lấy danh sách tài liệu"));
    }

    return await response.json();
  },

  async getDocument(workspaceId: string, docId: string): Promise<DocumentManifest> {
    const encodedPath = encodeDocPath(docId);
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${encodedPath}`;
    const response = await fetch(url, {
      headers: buildAuthHeaders(workspaceId),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Không thể xem thông tin tài liệu"));
    }

    return await response.json();
  },

  async getDocumentErrors(
    workspaceId: string,
    docIds: string[],
    options?: { signal?: AbortSignal }
  ): Promise<Record<string, DocumentError>> {
    const uniqueDocIds = Array.from(new Set(docIds.filter((id) => id.trim().length > 0))).slice(
      0,
      MAX_DOCUMENT_ERRORS_BATCH_SIZE
    );
    if (uniqueDocIds.length === 0) {
      return {};
    }

    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/errors`;
    const response = await fetch(url, {
      method: "POST",
      headers: buildAuthHeaders(workspaceId, { json: true }),
      body: JSON.stringify({ doc_ids: uniqueDocIds }),
      signal: options?.signal,
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Không thể tải chi tiết lỗi tài liệu"));
    }

    const data = (await response.json()) as DocumentErrorsBatchResponse;
    return data.errors ?? {};
  },

  async updateDocumentMetadata(
    workspaceId: string,
    docId: string,
    payload: { source_url?: string | null; show_quote?: boolean } | string | null
  ): Promise<DocumentManifest> {
    const encodedPath = encodeDocPath(docId);
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${encodedPath}/metadata`;
    const body =
      typeof payload === "object" && payload !== null
        ? payload
        : { source_url: payload };
    const response = await fetch(url, {
      method: "PATCH",
      headers: buildAuthHeaders(workspaceId, { json: true }),
      body: JSON.stringify(body),
    });

    if (!response.ok) {
      throw new Error(
        await parseKbError(response, "Không thể cập nhật thông tin trích dẫn tài liệu")
      );
    }

    return await response.json();
  },

  async listVersions(workspaceId: string, docId: string): Promise<DocumentMetadata[]> {
    const encodedPath = encodeDocPath(docId);
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${encodedPath}/versions`;
    const response = await fetch(url, {
      headers: buildAuthHeaders(workspaceId),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Không thể tải lịch sử phiên bản"));
    }

    return await response.json();
  },

  async listAuditEvents(
    workspaceId: string,
    docId: string,
    limit: number = 50
  ): Promise<AuditEvent[]> {
    const encodedPath = encodeDocPath(docId);
    const safeLimit = Math.max(1, Math.min(200, Math.floor(limit)));
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${encodedPath}/audit?limit=${safeLimit}`;
    const response = await fetch(url, {
      headers: buildAuthHeaders(workspaceId),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Không thể tải nhật ký kiểm toán"));
    }

    return await response.json();
  },

  async readVersionContent(
    workspaceId: string,
    docId: string,
    version: number
  ): Promise<string> {
    const encodedPath = encodeDocPath(docId);
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${encodedPath}/versions/${version}/content`;
    const response = await fetch(url, {
      headers: buildAuthHeaders(workspaceId),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Không thể tải nội dung phiên bản"));
    }

    return await response.text();
  },

  async uploadDocument(
    workspaceId: string,
    file: File,
    docId?: string,
    sourceUrl?: string,
    showQuote?: boolean
  ): Promise<OperationHandle> {
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/ingest`;
    const formData = new FormData();
    formData.append("file", file);
    if (docId && docId.trim().length > 0) {
      formData.append("doc_id", docId.trim());
    }
    if (sourceUrl && sourceUrl.trim().length > 0) {
      formData.append("source_url", sourceUrl.trim());
    }
    if (typeof showQuote === "boolean") {
      formData.append("show_quote", String(showQuote));
    }

    const response = await fetch(url, {
      method: "POST",
      headers: buildAuthHeaders(workspaceId),
      body: formData,
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Tải tệp lên thất bại"));
    }

    return await response.json();
  },

  async reconcile(
    workspaceId: string,
    actor?: string
  ): Promise<ReconcileResponse> {
    const query = actor && actor.trim().length > 0
      ? `?actor=${encodeURIComponent(actor.trim())}`
      : "";
    const url = `${ENV.API_BASE_URL}/api/v1/kb/reconcile${query}`;
    const response = await fetch(url, {
      method: "POST",
      headers: buildAuthHeaders(workspaceId),
    });

    if (!response.ok) {
      throw new Error(
        await parseKbError(response, "Đồng bộ lại kho tri thức thất bại")
      );
    }

    return await response.json();
  },

  async editDocument(
    workspaceId: string,
    docId: string,
    content: string
  ): Promise<OperationHandle> {
    const encodedPath = encodeDocPath(docId);
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${encodedPath}/edit`;
    const response = await fetch(url, {
      method: "POST",
      headers: buildAuthHeaders(workspaceId, { json: true }),
      body: JSON.stringify({
        content,
      }),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Lưu chỉnh sửa thất bại"));
    }

    return await response.json();
  },

  async reindexDocument(
    workspaceId: string,
    docId: string
  ): Promise<OperationHandle> {
    const encodedPath = encodeDocPath(docId);
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${encodedPath}/index`;
    const response = await fetch(url, {
      method: "POST",
      headers: buildAuthHeaders(workspaceId),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Kích hoạt index lại thất bại"));
    }

    return await response.json();
  },

  async rollbackDocument(
    workspaceId: string,
    docId: string,
    targetVersion: number
  ): Promise<OperationHandle> {
    const encodedPath = encodeDocPath(docId);
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${encodedPath}/rollback`;
    const response = await fetch(url, {
      method: "POST",
      headers: buildAuthHeaders(workspaceId, { json: true }),
      body: JSON.stringify({ target_version: targetVersion }),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Khôi phục phiên bản thất bại"));
    }

    return await response.json();
  },

  async retractDocument(
    workspaceId: string,
    docId: string
  ): Promise<OperationHandle> {
    const encodedPath = encodeDocPath(docId);
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${encodedPath}/retract`;
    const response = await fetch(url, {
      method: "POST",
      headers: buildAuthHeaders(workspaceId),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Thu hồi tài liệu thất bại"));
    }

    return await response.json();
  },

  async deleteDocument(
    workspaceId: string,
    docId: string
  ): Promise<OperationHandle> {
    const encodedPath = encodeDocPath(docId);
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${encodedPath}`;
    const response = await fetch(url, {
      method: "DELETE",
      headers: buildAuthHeaders(workspaceId),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Xóa tài liệu thất bại"));
    }

    return await response.json();
  },

  async queryKnowledge(
    workspaceId: string,
    payload: KnowledgeQueryRequest
  ): Promise<KnowledgeQueryResult> {
    const url = `${ENV.API_BASE_URL}/api/v1/kb/query`;
    const response = await fetch(url, {
      method: "POST",
      headers: buildAuthHeaders(workspaceId, { json: true }),
      body: JSON.stringify(payload),
    });

    if (!response.ok) {
      throw new Error(
        await parseKbError(response, "Truy xuất tri thức thất bại")
      );
    }

    return await response.json();
  },

  async cancelOperation(
    workspaceId: string,
    opId: string
  ): Promise<{ op_id: string; cancelled: boolean }> {
    const url = `${ENV.API_BASE_URL}/api/v1/kb/operations/${encodeURIComponent(opId)}/cancel`;
    const response = await fetch(url, {
      method: "POST",
      headers: buildAuthHeaders(workspaceId),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Hủy tác vụ thất bại"));
    }

    return await response.json();
  },

  async getOperation(workspaceId: string, opId: string): Promise<OperationEvent> {
    const url = `${ENV.API_BASE_URL}/api/v1/kb/operations/${encodeURIComponent(opId)}`;
    const response = await fetch(url, {
      headers: buildAuthHeaders(workspaceId),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Không thể lấy thông tin tiến trình"));
    }

    return await response.json();
  },

  async getOperationsBatch(
    workspaceId: string,
    opIds: string[],
    options?: { signal?: AbortSignal }
  ): Promise<OperationsStatusBatchResponse> {
    const uniqueOpIds = Array.from(
      new Set(opIds.map((id) => id.trim()).filter((id) => id.length > 0))
    );
    if (uniqueOpIds.length === 0) {
      return { operations: {}, missing_op_ids: [] };
    }

    const url = `${ENV.API_BASE_URL}/api/v1/kb/operations/status`;
    const operations: Record<string, OperationEvent> = {};
    const missingOpIds: string[] = [];

    for (let offset = 0; offset < uniqueOpIds.length; offset += MAX_OPERATIONS_STATUS_BATCH_SIZE) {
      const chunk = uniqueOpIds.slice(offset, offset + MAX_OPERATIONS_STATUS_BATCH_SIZE);
      const response = await fetch(url, {
        method: "POST",
        headers: buildAuthHeaders(workspaceId, { json: true }),
        body: JSON.stringify({ op_ids: chunk }),
        signal: options?.signal,
      });

      if (!response.ok) {
        throw new Error(await parseKbError(response, "Không thể lấy thông tin tiến trình"));
      }

      const data = (await response.json()) as OperationsStatusBatchResponse;
      if (data.operations) {
        Object.assign(operations, data.operations);
      }
      if (Array.isArray(data.missing_op_ids)) {
        missingOpIds.push(...data.missing_op_ids);
      }
    }

    return {
      operations,
      missing_op_ids: missingOpIds,
    };
  },

  async subscribeWorkspaceEvents(
    workspaceId: string,
    onEvent: (event: OperationEvent) => void,
    options: SubscribeEventsOptions = {}
  ): Promise<void> {
    const url = `${ENV.API_BASE_URL}/api/v1/kb/operations/events`;
    await streamSseEvents(url, workspaceId, onEvent, options);
  },

  async subscribeOperationEvents(
    workspaceId: string,
    opId: string,
    onEvent: (event: OperationEvent) => void,
    options: SubscribeEventsOptions = {}
  ): Promise<void> {
    const url = `${ENV.API_BASE_URL}/api/v1/kb/operations/${encodeURIComponent(opId)}/events`;
    await streamSseEvents(url, workspaceId, onEvent, options);
  },

  async waitForOperation(
    workspaceId: string,
    opId: string,
    options: WaitForOperationOptions = {}
  ): Promise<OperationEvent> {
    const {
      timeoutMs = 180000,
      pollIntervalMs = 1000,
      signal,
      onEvent,
    } = options;
    const deadline = Date.now() + timeoutMs;
    const timeoutSeconds = Math.max(1, Math.round(timeoutMs / 1000));

    if (signal?.aborted) {
      throw new DOMException("Aborted", "AbortError");
    }

    const sseController = new AbortController();
    let timedOut = false;
    const onExternalAbort = () => sseController.abort();
    signal?.addEventListener("abort", onExternalAbort, { once: true });

    const remainingBeforeSse = Math.max(0, deadline - Date.now());
    const timeoutTimer = setTimeout(() => {
      timedOut = true;
      sseController.abort();
    }, remainingBeforeSse);

    let terminalEvent: OperationEvent | null = null;
    try {
      await portalKbService.subscribeOperationEvents(
        workspaceId,
        opId,
        (ev) => {
          onEvent?.(ev);
          if (isTerminalOperationStatus(ev.status)) {
            terminalEvent = ev;
            sseController.abort();
          }
        },
        {
          signal: sseController.signal,
          onError: () => {
            // Fall back to getOperation polling below
          },
        }
      );
    } finally {
      clearTimeout(timeoutTimer);
      signal?.removeEventListener("abort", onExternalAbort);
    }

    if (terminalEvent) {
      return terminalEvent;
    }

    if (signal?.aborted) {
      throw new DOMException("Aborted", "AbortError");
    }

    if (timedOut || Date.now() >= deadline) {
      throw new Error(
        `Tác vụ ${opId.slice(0, 8)} chưa hoàn tất sau ${timeoutSeconds} giây.`
      );
    }

    // Fallback to getOperation polling when SSE failed or disconnected early
    while (Date.now() < deadline) {
      if (signal?.aborted) {
        throw new DOMException("Aborted", "AbortError");
      }
      const ev = await portalKbService.getOperation(workspaceId, opId);
      onEvent?.(ev);
      if (isTerminalOperationStatus(ev.status)) {
        return ev;
      }
      const remaining = deadline - Date.now();
      if (remaining <= 0) {
        break;
      }
      await sleepWithSignal(Math.min(pollIntervalMs, remaining), signal);
    }

    throw new Error(
      `Tác vụ ${opId.slice(0, 8)} chưa hoàn tất sau ${timeoutSeconds} giây.`
    );
  },
};
