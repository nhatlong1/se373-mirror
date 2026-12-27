export type DocumentState =
  | "NONE"
  | "STORED"
  | "ACTIVE"
  | "RETRACTED"
  | "DELETED";

export type OperationKind =
  | "ingest"
  | "index"
  | "rollback"
  | "retract"
  | "delete"
  | "ingest_directory";

export type OperationStage =
  | "ACCEPTED"
  | "PARSED"
  | "EMBEDDED"
  | "STORED"
  | "ACTIVE"
  | "RETRACTED"
  | "DELETED";

export type OperationStatus =
  | "QUEUED"
  | "RUNNING"
  | "SUCCEEDED"
  | "FAILED"
  | "UNCHANGED"
  | "SKIPPED"
  | "CANCELLED";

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
  state: DocumentState | string;
  active_version: number;
  latest_version: number;
  updated_at: string;
  source_url?: string | null;
  show_quote?: boolean;
  has_error?: boolean;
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

export interface DocumentErrorsBatchResponse {
  errors: Record<string, DocumentError>;
}

export interface OperationsStatusBatchResponse {
  operations: Record<string, OperationEvent>;
  missing_op_ids: string[];
}

export interface DocumentManifest {
  schema_version?: number;
  workspace_id: string;
  doc_id: string;
  doc_key: string;
  doc_type: string;
  state: DocumentState | string;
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
  source_url?: string | null;
  show_quote?: boolean;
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

export type OperationErrorCode =
  | "INVALID_PATH"
  | "INVALID_WORKSPACE"
  | "UNSUPPORTED_TYPE"
  | "PARSE_FAILED"
  | "ZERO_CHUNKS"
  | "EMBED_REJECTED"
  | "EMBED_DIM_MISMATCH"
  | "S3_WRITE_FAILED"
  | "INDEX_FAILED"
  | "QUEUE_FULL"
  | "STATE_CONFLICT"
  | "NOT_FOUND"
  | "INTERNAL";

export interface OperationErrorInfo {
  code: OperationErrorCode | string;
  message: string;
}

export interface OperationHandle {
  op_id: string;
  kind: OperationKind | string;
  workspace_id: string;
  doc_id: string;
  parent_id?: string | null;
  status: OperationStatus | string;
  submitted_at: string;
}

export interface ReconcileResponse {
  workspace_id?: string | null;
  actor: string;
  stats: {
    documents_checked?: number;
    resumed_stored?: number;
    repaired_active?: number;
    skipped_in_flight?: number;
    purged_retracted?: number;
    [key: string]: unknown;
  };
}

export type KnowledgeQueryMethod = "hybrid" | "dense" | "sparse";

export type KnowledgeQueryTask =
  | "search"
  | "qa"
  | "factchecking"
  | "classification"
  | "clustering"
  | "similarity";

export interface KnowledgeQueryRequest {
  query_text: string;
  top_k?: number;
  relevance_threshold?: number | null;
  prefetch_limit?: number;
  method?: KnowledgeQueryMethod;
  task?: KnowledgeQueryTask;
  coalesce?: boolean;
  max_chunks_per_doc?: number;
}

export interface RetrievedChunkMetadata {
  doc_id: string;
  title: string;
  version: number;
  location: string;
  heading_path?: string[];
  chunk_index: number;
  chunk_count: number;
  page_content: string;
  is_staging?: boolean;
  [key: string]: unknown;
}

export interface RetrievedChunk {
  similarity: number;
  fused_rank: number;
  coalesced_chunk_indices?: number[];
  chunk_metadata: RetrievedChunkMetadata;
}

export interface KnowledgeQueryResult {
  workspace_id: string;
  status: "RETRIEVED" | "INSUFFICIENT_KNOWLEDGE" | string;
  relevance_threshold: number;
  chunks: RetrievedChunk[];
}

export interface OperationEvent {
  op_id: string;
  parent_id?: string | null;
  kind: OperationKind | string;
  workspace_id: string;
  doc_id: string;
  seq: number;
  at: string;
  status: OperationStatus | string;
  stage: OperationStage | string;
  stage_index: number;
  stage_count: number;
  progress?: [number, number] | null;
  failed_stage?: OperationStage | string | null;
  error?: OperationErrorInfo | null;
  doc_state?: DocumentState | string | null;
  version?: number | null;
  document_entry?: IndexDocumentEntry | null;
}

export interface ResolvedPortalStatus {
  status: PortalIndexStatus;
  stage?: string | null;
  stageIndex?: number | null;
  stageCount?: number | null;
  progress?: [number, number] | null;
  operationKind?: OperationKind | string | null;
  errorCode?: OperationErrorCode | string | null;
  errorReason?: string | null;
  errorStage?: string | null;
  errorAt?: string | null;
}
