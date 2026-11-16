import { ENV } from "@/config/env";
import { authService } from "./authService";
import {
  DirectoryIndex,
  DocumentManifest,
  DocumentMetadata,
  OperationHandle,
  OperationEvent,
} from "@/types/portal";

function getHeaders(workspaceId: string, extraHeaders?: Record<string, string>): Record<string, string> {
  const headers: Record<string, string> = {
    "X-Workspace-Id": workspaceId,
    ...extraHeaders,
  };
  const token = authService.getToken();
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  return headers;
}

export const portalKbService = {
  async listDocuments(workspaceId: string): Promise<DirectoryIndex> {
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents?workspace_id=${encodeURIComponent(workspaceId)}`;
    const response = await fetch(url, {
      headers: getHeaders(workspaceId),
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({ detail: "Không thể lấy danh sách tài liệu" }));
      throw new Error(err.detail || `Lỗi tải danh mục: ${response.status}`);
    }

    return await response.json();
  },

  async getDocument(workspaceId: string, docId: string): Promise<DocumentManifest> {
    const cleanDocId = docId.startsWith("/") ? docId.slice(1) : docId;
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${cleanDocId}?workspace_id=${encodeURIComponent(workspaceId)}`;
    const response = await fetch(url, {
      headers: getHeaders(workspaceId),
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({ detail: "Không thể xem thông tin tài liệu" }));
      throw new Error(err.detail || `Lỗi tải tài liệu: ${response.status}`);
    }

    return await response.json();
  },

  async listVersions(workspaceId: string, docId: string): Promise<DocumentMetadata[]> {
    const cleanDocId = docId.startsWith("/") ? docId.slice(1) : docId;
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${cleanDocId}/versions?workspace_id=${encodeURIComponent(workspaceId)}`;
    const response = await fetch(url, {
      headers: getHeaders(workspaceId),
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({ detail: "Không thể tải lịch sử phiên bản" }));
      throw new Error(err.detail || `Lỗi lịch sử phiên bản: ${response.status}`);
    }

    return await response.json();
  },

  async readVersionContent(workspaceId: string, docId: string, version: number): Promise<string> {
    const cleanDocId = docId.startsWith("/") ? docId.slice(1) : docId;
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${cleanDocId}/versions/${version}/content?workspace_id=${encodeURIComponent(workspaceId)}`;
    const response = await fetch(url, {
      headers: getHeaders(workspaceId),
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({ detail: "Không thể tải nội dung phiên bản" }));
      throw new Error(err.detail || `Lỗi tải nội dung: ${response.status}`);
    }

    return await response.text();
  },

  async uploadDocument(
    workspaceId: string,
    file: File,
    actor: string = "owner",
    docId?: string
  ): Promise<OperationHandle> {
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/ingest?workspace_id=${encodeURIComponent(workspaceId)}`;
    const formData = new FormData();
    formData.append("file", file);
    formData.append("actor", actor);
    if (docId && docId.trim().length > 0) {
      formData.append("doc_id", docId.trim());
    }

    const headers = getHeaders(workspaceId);
    // Don't set Content-Type header so browser sets multipart boundary automatically

    const response = await fetch(url, {
      method: "POST",
      headers,
      body: formData,
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({ detail: "Tải tệp lên thất bại" }));
      throw new Error(err.detail || `Lỗi tải tệp: ${response.status}`);
    }

    return await response.json();
  },

  async editDocument(
    workspaceId: string,
    docId: string,
    content: string,
    actor: string = "owner"
  ): Promise<OperationHandle> {
    const cleanDocId = docId.startsWith("/") ? docId.slice(1) : docId;
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${cleanDocId}/edit?workspace_id=${encodeURIComponent(workspaceId)}`;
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
      const err = await response.json().catch(() => ({ detail: "Lưu chỉnh sửa thất bại" }));
      throw new Error(err.detail || `Lỗi chỉnh sửa: ${response.status}`);
    }

    return await response.json();
  },

  async reindexDocument(workspaceId: string, docId: string, actor: string = "owner"): Promise<OperationHandle> {
    const cleanDocId = docId.startsWith("/") ? docId.slice(1) : docId;
    const url = `${ENV.API_BASE_URL}/api/v1/kb/documents/${cleanDocId}/index?workspace_id=${encodeURIComponent(workspaceId)}&actor=${encodeURIComponent(actor)}`;
    const response = await fetch(url, {
      method: "POST",
      headers: getHeaders(workspaceId),
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({ detail: "Kích hoạt index lại thất bại" }));
      throw new Error(err.detail || `Lỗi reindex: ${response.status}`);
    }

    return await response.json();
  },

  async getOperation(workspaceId: string, opId: string): Promise<OperationEvent> {
    const url = `${ENV.API_BASE_URL}/api/v1/kb/operations/${encodeURIComponent(opId)}?workspace_id=${encodeURIComponent(workspaceId)}`;
    const response = await fetch(url, {
      headers: getHeaders(workspaceId),
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({ detail: "Không thể lấy thông tin tiến trình" }));
      throw new Error(err.detail || `Lỗi tác vụ: ${response.status}`);
    }

    return await response.json();
  },
};
