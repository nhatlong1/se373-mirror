export type PortalIndexStatus =
  | "pending"
  | "indexing"
  | "indexed"
  | "failed"
  | "retracted"
  | "deleted";

export interface IndexDocumentEntry {
  doc_id: string;
  doc_key: string;
  state: "NONE" | "STORED" | "ACTIVE" | "RETRACTED" | "DELETED" | string;
  active_version: number;
  latest_version: number;
  updated_at: string;
  index_status?: PortalIndexStatus | string | null;
  error_reason?: string | null;
}

export interface DirectoryIndex {
  schema_version?: number;
  workspace_id: string;
  updated_at: string;
  documents: IndexDocumentEntry[];
}

export interface DocumentMetadata {
  schema_version?: number;
  doc_id: string;
  doc_key: string;
  version: number;
  filename: string;
  doc_type: string;
  title: string;
  size_bytes: number;
  sha256: string;
  content_key: string;
  created_at: string;
  created_by: string;
  indexed_at?: string | null;
  chunk_count?: number | null;
  content_deleted_at?: string | null;
}

export interface DocumentError {
  stage: string;
  message: string;
  at: string;
}

export interface DocumentManifest {
  schema_version?: number;
  workspace_id: string;
  doc_id: string;
  doc_key: string;
  doc_type: string;
  state: string;
  latest_version: number;
  latest_sha256: string;
  active_version: number;
  active_sha256: string;
  indexed_version?: number | null;
  created_at: string;
  updated_at: string;
  retracted_at?: string | null;
  retracted_by?: string | null;
  deleted_at?: string | null;
  deleted_by?: string | null;
  last_error?: DocumentError | null;
  index_status?: PortalIndexStatus | string | null;
  error_reason?: string | null;
}

export interface AuditEvent {
  event_id: string;
  at: string;
  actor: string;
  doc_id: string;
  event: string;
  from_state: string;
  to_state: string;
  version: number;
  sha256: string;
  detail: Record<string, unknown>;
}

export interface OperationHandle {
  op_id: string;
  kind: string;
  workspace_id: string;
  doc_id?: string | null;
  parent_id?: string | null;
  status: string;
  submitted_at: string;
}

export interface OperationEvent {
  op_id: string;
  kind?: string;
  status: string;
  stage: string;
  stage_index?: number;
  stage_count?: number;
  workspace_id: string;
  doc_id?: string | null;
  seq?: number;
  at: string;
  error?: {
    code?: string;
    message?: string;
  } | null;
}
