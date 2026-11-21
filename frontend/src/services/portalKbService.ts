import { ENV } from "@/config/env";
import { authService } from "./authService";
import {
  AuditEvent,
  DirectoryIndex,
  DocumentManifest,
  DocumentMetadata,
  OperationHandle,
  OperationEvent,
} from "@/types/portal";

function getHeaders(
  workspaceId: string,
  extraHeaders?: Record<string, string>
): Record<string, string> {
  const headers: Record<string, string> = {
    "X-Workspace-ID": workspaceId,
    ...extraHeaders,
  };
  const token = authService.getToken();
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  return headers;
}

function encodeDocPath(docId: string): string {
  const trimmed = docId.startsWith("/") ? docId.slice(1) : docId;
  return trimmed
    .split("/")
    .filter((seg) => seg.length > 0)
    .map((seg) => encodeURIComponent(seg))
    .join("/");
}

async function parseKbError(response: Response, fallback: string): Promise<string> {
  try {
    const data = await response.json();
    if (data && typeof data === "object") {
      const errObj = (data as { error?: { detail?: unknown }; detail?: unknown }).error;
      if (errObj && typeof errObj.detail === "string" && errObj.detail.trim()) {
        return errObj.detail;
      }
      const directDetail = (data as { detail?: unknown }).detail;
      if (typeof directDetail === "string" && directDetail.trim()) {
        return directDetail;
      }
    }
  } catch {
    // Ignore non-JSON error body
  }
  return `${fallback} (${response.status})`;
}

export const portalKbService = {
  async listDocuments(workspaceId: string): Promise<DirectoryIndex> {
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents`;
    const response = await fetch(url, {
      headers: getHeaders(workspaceId),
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
      headers: getHeaders(workspaceId),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Không thể xem thông tin tài liệu"));
    }

    return await response.json();
  },

  async listVersions(workspaceId: string, docId: string): Promise<DocumentMetadata[]> {
    const encodedPath = encodeDocPath(docId);
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${encodedPath}/versions`;
    const response = await fetch(url, {
      headers: getHeaders(workspaceId),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Không thể tải lịch sử phiên bản"));
    }

    return await response.json();
  },

  async listAuditEvents(workspaceId: string, docId: string): Promise<AuditEvent[]> {
    const encodedPath = encodeDocPath(docId);
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${encodedPath}/audit`;
    const response = await fetch(url, {
      headers: getHeaders(workspaceId),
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
      headers: getHeaders(workspaceId),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Không thể tải nội dung phiên bản"));
    }

    return await response.text();
  },

  async uploadDocument(
    workspaceId: string,
    file: File,
    actor: string = "owner",
    docId?: string
  ): Promise<OperationHandle> {
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/ingest`;
    const formData = new FormData();
    formData.append("file", file);
    formData.append("actor", actor);
    if (docId && docId.trim().length > 0) {
      formData.append("doc_id", docId.trim());
    }

    const response = await fetch(url, {
      method: "POST",
      headers: getHeaders(workspaceId),
      body: formData,
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Tải tệp lên thất bại"));
    }

    return await response.json();
  },

  async editDocument(
    workspaceId: string,
    docId: string,
    content: string,
    actor: string = "owner"
  ): Promise<OperationHandle> {
    const encodedPath = encodeDocPath(docId);
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${encodedPath}/edit`;
    const response = await fetch(url, {
      method: "POST",
      headers: getHeaders(workspaceId, {
        "Content-Type": "application/json",
      }),
      body: JSON.stringify({
        content,
        actor,
      }),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Lưu chỉnh sửa thất bại"));
    }

    return await response.json();
  },

  async reindexDocument(
    workspaceId: string,
    docId: string,
    actor: string = "owner"
  ): Promise<OperationHandle> {
    const encodedPath = encodeDocPath(docId);
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${encodedPath}/index?actor=${encodeURIComponent(actor)}`;
    const response = await fetch(url, {
      method: "POST",
      headers: getHeaders(workspaceId),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Kích hoạt index lại thất bại"));
    }

    return await response.json();
  },

  async getOperation(workspaceId: string, opId: string): Promise<OperationEvent> {
    const url = `${ENV.API_BASE_URL}/api/v1/kb/operations/${encodeURIComponent(opId)}`;
    const response = await fetch(url, {
      headers: getHeaders(workspaceId),
    });

    if (!response.ok) {
      throw new Error(await parseKbError(response, "Không thể lấy thông tin tiến trình"));
    }

    return await response.json();
  },
};
