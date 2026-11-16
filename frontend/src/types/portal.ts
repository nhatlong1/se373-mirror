export interface IndexDocumentEntry {
  doc_id: string;
  doc_key: string;
  state: "pending" | "indexing" | "indexed" | "failed" | "retracted";
  active_version: number;
  latest_version: number;
  updated_at: string;
  error_reason?: string | null;
  error_code?: string | null;
}

export interface DirectoryIndex {
  workspace_id: string;
  updated_at: string;
  documents: IndexDocumentEntry[];
}

export interface DocumentMetadata {
  doc_id: string;
  doc_key: string;
  version: number;
  filename: string;
  doc_type: "plaintext" | "pdf" | "table" | string;
  title: string;
  size_bytes: number;
  sha256: string;
  content_key: string;
  created_at: string;
  created_by: string;
}

export interface DocumentHistoryEntry {
  version: number;
  sha256: string;
  created_at: string;
  created_by: string;
  status: "active" | "superseded" | "retracted" | string;
  audit_note?: string;
}

export interface DocumentManifest {
  doc_id: string;
  doc_key: string;
  state: string;
  active_version: number;
  latest_version: number;
  metadata: DocumentMetadata;
  history: DocumentHistoryEntry[];
}

export interface OperationHandle {
  op_id: string;
  workspace_id: string;
  doc_id?: string | null;
  kind: string;
  status: "pending" | "running" | "completed" | "failed" | string;
  submitted_at: string;
}

export interface OperationEvent {
  event_id: string;
  op_id: string;
  timestamp: string;
  stage: string;
  message: string;
  detail?: string | null;
}
