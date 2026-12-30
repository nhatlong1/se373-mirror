/** Types of the portal configuration & connection block (P3-T11, backend api/v1/endpoints/portal.py). */

export type WidgetThemeMode = "light" | "dark";

// S6
export interface AssistantConfig {
  assistant_name: string;
  greeting: string;
  brand_voice: string;
  staff_hours: string | null;
  widget_theme?: WidgetThemeMode;
}

/** GET response: stored values, plus whether the stored greeting already has the AI notice. */
export interface AssistantConfigView extends AssistantConfig {
  greeting_has_ai_notice: boolean;
}

// S7
/** What sends a reply to staff review before the customer sees it (backend core/config.py ReviewTrigger). */
export type ReviewTrigger = "complaint" | "refund_return" | "human_request" | "angry" | "ungrounded_facts";

export interface ApiProfile {
  name?: string | null;
  industry?: string | null;
  timezone?: string | null;
  locations?: { id?: string; name?: string; address?: string }[];
}

export interface BusinessConfig {
  brand_name: string;
  hotline: string | null;
  zalo: string | null;
  kb_relevance_threshold: number;
  profile_retention_days: number;
  review_triggers: ReviewTrigger[];
}

export interface BusinessConfigView extends BusinessConfig {
  api_profile: ApiProfile;
}

/** One dynamic input declared by `/meta` for `create_booking` (e.g. "Số người", "Loại hoa"). */
export interface BusinessApiExtraFieldView {
  name: string;
  label: string;
  type: string;
  required: boolean;
  choices?: string[] | null;
  description?: string | null;
}

export interface BusinessApiCapabilitiesView {
  has_order: boolean;
  has_booking: boolean;
  has_stock: boolean;
  has_product?: boolean;
  request_types: string[];
  enabled_tools: string[];
  booking_extra_fields: BusinessApiExtraFieldView[];
}

/** Why a generic tool is off: no Business API address, `/meta` not synced yet, or `/meta` lacks its group. */
export type GenericToolOffReason = "not_connected" | "not_synced" | "not_declared";

/** One standard tool of Business API Contract v1.0 and whether this workspace has it on (labels come from the backend). */
export interface GenericToolStatus {
  name: string;
  label: string;
  endpoint: string;
  capability: string;
  description: string;
  write: boolean;
  enabled: boolean;
  reason?: GenericToolOffReason | null;
  reason_text?: string | null;
}

export interface BusinessApiView {
  connected: boolean;
  business_api_url: string | null;
  token_saved: boolean;
  meta_synced: boolean;
  api_profile: ApiProfile;
  capabilities: BusinessApiCapabilitiesView | null;
  generic_tools?: GenericToolStatus[];
}

export interface BusinessApiUpdate {
  business_api_url: string | null;
  /** Write-only: sent once, sealed server-side, never returned. */
  business_api_token?: string | null;
  clear_token?: boolean;
}

export interface BusinessApiCheckResult {
  ok: boolean;
  checked_at: string;
  checks: ConnectionCheck[];
  capabilities: BusinessApiCapabilitiesView | null;
  api_profile: ApiProfile;
  generic_tools?: GenericToolStatus[];
}

// S8
export interface WidgetConfigView {
  workspace_id: string;
  public_key: string;
  allowed_domains: string[];
}

// S9
export interface ConnectionCheck {
  key: string;
  label: string;
  ok: boolean;
  detail: string;
}

export interface FanpageView {
  connected: boolean;
  page_id: string | null;
  page_name: string | null;
  token_saved: boolean;
  token_updated_at: string | null;
  callback_url: string | null;
  callback_path: string;
  app_secret_configured: boolean;
  verify_token_configured: boolean;
  webhook_verified_at: string | null;
  page_subscribed: boolean | null;
  last_check_at: string | null;
  last_check_ok: boolean | null;
  last_checks: ConnectionCheck[];
  /** P3-T12: real Messenger traffic (newest first). Never the message text, never the token. */
  last_message_at: string | null;
  recent_sends: MessengerSend[];
}

export type MessengerSendStatus = "sent" | "blocked" | "failed";

export interface MessengerSend {
  at: string;
  kind: "greeting" | "reply" | "review_reply" | "ticket_update" | "notice" | "manual" | string;
  status: MessengerSendStatus;
  reason: string | null;
  detail: string;
  /** Last digits of the customer's page-scoped id */
  recipient: string;
  run_id: string | null;
}

export interface FanpageUpdate {
  page_id: string;
  page_name?: string | null;
  /** Write-only: sent once, sealed server-side, never returned. */
  page_access_token?: string | null;
}

export interface FanpageCheckResult {
  ok: boolean;
  checked_at: string;
  checks: ConnectionCheck[];
}

// S10
export interface DashboardData {
  workspace_id: string;
  days: number;
  totals: {
    runs: number;
    conversations: number;
    avg_latency_ms: number | null;
    p95_latency_ms: number | null;
    total_tokens: number;
    avg_tokens_per_run: number | null;
    estimated_cost_usd: number;
    errors: number;
    flagged?: number;
    degraded?: number;
    pending_reviews: number;
    api_unavailable_tool_calls?: number;
  };
  by_status?: Record<string, number>;
  by_flag?: Record<string, number>;
  by_handler: Record<string, number>;
  by_use_case: Record<string, number>;
  by_intent: Record<string, number>;
  by_channel: Record<string, number>;
  uc08_verdicts: Record<string, number>;
  staff_reviews: Record<string, number>;
  tickets: {
    total: number;
    by_status: Record<string, number>;
    by_priority: Record<string, number>;
  };
  series: { date: string; runs: number; conversations: number; cost_usd: number }[];
}

// S11
export type RunStatus = "success" | "degraded" | "flagged" | "pending_review" | "error";

export interface TraceRunSummary {
  run_id: string;
  langfuse_trace_id?: string | null;
  langfuse_url?: string | null;
  conversation_id: string;
  channel: "widget" | "messenger";
  timestamp: string;
  handler: string;
  use_cases: string[];
  intent: string | null;
  status: RunStatus;
  latency_ms: number | null;
  total_tokens: number;
  estimated_cost_usd: number;
  tool_calls_count: number;
  uc08_verdict: string | null;
  staff_review: string | null;
  input_preview: string;
  reply_preview: string;
  /** Messenger only (P3-T12): did the answer reach the customer */
  delivery?: MessengerSendStatus | null;
  /** Highlights worth a look (services/trace_explorer.py flags) */
  flags?: TraceFlag[];
}

export type TraceFlag =
  | "staff_review"
  | "uc08_blocked"
  | "uc08_revised"
  | "no_info"
  | "tool_failed"
  | "retried"
  | "flagged"
  | "llm_error"
  | "missing_intent"
  | "api_unavailable"
  | "money_guard";

export interface TraceDelivery {
  timestamp?: string;
  kind?: string;
  status: MessengerSendStatus;
  reason?: string | null;
  detail?: string;
  message_ids?: string[];
}

export interface TraceListResponse {
  workspace_id: string;
  total: number;
  runs: TraceRunSummary[];
}

export interface TraceExportParams {
  since?: string;
  until?: string;
  limit?: number;
}

export interface TraceExportResult {
  blob: Blob;
  filename: string;
}

export interface TraceNode {
  node: string;
  latency_ms?: number;
  status?: string;
  scope: "workflow" | "uc03" | "staff_review";
  error?: string;
  /** Short input / output of the step (agents/orchestrator/trace_steps.py) */
  summary?: { input?: Record<string, unknown>; output?: Record<string, unknown> };
}

/** Branch the turn graph took at a fork, and why */
export interface TraceRouting {
  after: string;
  route: string;
  reason: string;
}

export interface TraceToolCall {
  tool_name: string;
  arguments: unknown;
  output: unknown;
  latency_ms?: number;
  status?: string;
  error?: string;
  metadata?: Record<string, unknown>;
}

export interface TraceTokenSource {
  source: string;
  total_tokens: number;
  prompt_tokens: number;
  completion_tokens: number;
  estimated_cost_usd: number;
  llm_calls?: number | null;
}

export interface TraceRetrievalDoc {
  doc_id?: string;
  version?: number | null;
  title?: string;
  section?: string;
  score?: number | null;
  chunk_text?: string;
  /** Dense (cosine) similarity of the chunk */
  dense_score?: number | null;
  /** Sparse score, when the retriever returns one */
  sparse_score?: number | null;
  /** Zero-based position in the hybrid (dense + sparse, RRF) result before gating */
  fused_rank?: number | null;
  chunk_index?: number | null;
  source_url?: string | null;
  show_quote?: boolean | null;
}

export interface TraceEmbeddingCall {
  operation?: string;
  batch_size?: number;
  latency_ms?: number;
  status?: string;
  model_name?: string;
  error?: string;
  metadata?: Record<string, unknown>;
  prompt_tokens?: number;
  total_tokens?: number;
  estimated_cost_usd?: number;
  unpriced_model?: boolean;
}

export interface TraceLlmCall {
  model_name?: string;
  latency_ms?: number;
  prompt_tokens?: number;
  completion_tokens?: number;
  total_tokens?: number;
  status?: string;
  unpriced_model?: boolean;
  error?: string;
}

export interface TraceLlmError {
  model_name?: string;
  latency_ms?: number;
  status?: string;
  error?: string;
}

export interface TraceFastPath {
  /** Workflow fast_reply shape (agents/orchestrator/graph.py) */
  kind?: string;
  skipped?: string[];
  /** UC-03 deterministic read fast path shape (agents/uc03_agent/agent.py) */
  used?: boolean;
  tool?: string;
  intent?: string | null;
  confidence?: number | null;
}

export interface TraceCompactionInfo {
  compacted?: boolean;
  turn?: number | null;
  messages_before?: number | null;
  messages_after?: number | null;
  latency_ms?: number | null;
  rejected?: string | boolean | null;
  summary?: string | null;
  [key: string]: unknown;
}

export interface TraceRunDetail {
  summary: TraceRunSummary;
  langfuse_trace_id?: string | null;
  langfuse_url?: string | null;
  workspace_id: string;
  nodes: TraceNode[];
  routing?: TraceRouting[];
  classification: Record<string, unknown> | null;
  retrieval: {
    no_info?: boolean;
    reason?: string | null;
    query?: string | null;
    attempts?: number | null;
    documents?: TraceRetrievalDoc[];
    citations?: {
      doc_id?: string;
      title?: string;
      section?: string;
      quote?: string;
      source_url?: string | null;
      show_quote?: boolean | null;
    }[];
  } | null;
  tool_calls: TraceToolCall[];
  deliveries?: TraceDelivery[];
  skills: { skill: string; node: string }[];
  reviewer: {
    final_verdict?: string;
    final_reply?: string;
    rounds?: unknown[];
    [key: string]: unknown;
  } | null;
  review: {
    uc08_verdict: string | null;
    staff_status: string | null;
    staff_reason: string | null;
    review_id: string | null;
  };
  tokens: {
    total_tokens: number;
    prompt_tokens: number;
    completion_tokens: number;
    estimated_cost_usd: number;
    sources: TraceTokenSource[];
    embedding_tokens?: number;
    embedding_cost_usd?: number;
    has_unpriced_model?: boolean;
    unpriced_models?: string[];
  };
  memory: { history_turns?: number } | null;
  compaction: TraceCompactionInfo | null;
  ticket_branch: Record<string, unknown>[];
  money_guard: Record<string, unknown> | null;
  confirmations: Record<string, unknown>[];
  embedding_calls?: TraceEmbeddingCall[];
  llm_calls?: TraceLlmCall[];
  llm_errors?: TraceLlmError[];
  fast_path?: TraceFastPath | null;
  errors: string[];
  input_message: string | null;
  final_response: string | null;
  raw: Record<string, unknown>[];
}

// Staff Management (Issue #92)
export interface StaffMember {
  user_id: string;
  username: string;
  email: string;
  full_name: string;
  role: "staff";
  is_active: boolean;
  workspace_id: string;
  created_at: string;
}

export interface StaffListResponse {
  workspace_id: string;
  staff: StaffMember[];
}

export interface StaffCreatePayload {
  username: string;
  email: string;
  password: string;
  full_name?: string;
}

export interface StaffUpdatePayload {
  is_active?: boolean;
  password?: string;
  full_name?: string;
}

export interface StaffDeleteResponse {
  status: string;
  user_id: string;
  workspace_id: string;
}

// Readiness & Langfuse Telemetry (GET /health/ready, backend schemas/common.py)
export interface LangfuseTelemetryStatus {
  enabled: boolean;
  auth_verified: boolean | null;
  error_count: number;
  last_error: string | null;
}

export interface SseDeliveryWorkerStatus {
  enqueued: number;
  flushed: number;
  dropped: number;
  batches_flushed: number;
  errors: number;
  pending: number;
  running: boolean;
}

export interface MessengerQueueStatus {
  mode: string;
  running: boolean;
  enqueued: number;
  succeeded: number;
  retried: number;
  dead_lettered: number;
  dropped: number;
  pending: number;
  failed?: number;
}

export type DependencyHealthStatus = "ok" | "degraded" | "unhealthy";

export interface DependencyHealth {
  status: DependencyHealthStatus;
  latency_ms: number | null;
  error: string | null;
}

export type ReadinessStatus = "ok" | "degraded" | "unhealthy";

export interface ReadinessResponse {
  status: ReadinessStatus;
  version: string;
  timestamp: string;
  telemetry: LangfuseTelemetryStatus;
  sse_delivery_worker?: SseDeliveryWorkerStatus | null;
  messenger_queue?: MessengerQueueStatus | null;
  dependencies?: Record<string, DependencyHealth>;
}
