/**
 * Centralized Vietnamese display labels and safe fallback helpers for
 * Business Portal, authentication, and Staff Console workflows.
 *
 * Re-exports shared maps from `./labels` so there is a single source of truth
 * and no duplicate definitions across the frontend.
 */

export {
  USE_CASE_LABELS,
  getUseCaseLabel,
  TOOL_LABELS,
  toolLabel,
  SKILL_LABELS,
  skillLabel,
  REVIEW_VERDICT_LABELS,
  REVIEW_STATUS_LABELS,
  REVIEW_RULE_LABELS,
  SEVERITY_LABELS,
  WORKSPACE_LABELS,
  workspaceLabel,
  DELIVERY_STATUS_META,
  DELIVERY_KIND_LABELS,
  SEND_REASON_LABELS,
  getDeliveryStatusMeta,
  getDeliveryKindLabel,
  getSendReasonLabel,
} from "./labels";

import type { RunStatus } from "@/types/portalConfig";
import {
  REVIEW_STATUS_LABELS,
  REVIEW_VERDICT_LABELS,
} from "./labels";

function normalizeLower(value?: string | null): string {
  return (value ?? "").trim().toLowerCase();
}

function normalizeUpper(value?: string | null): string {
  return (value ?? "").trim().toUpperCase();
}

/** User roles (UserRole). */
export const USER_ROLE_LABELS: Record<string, string> = {
  owner: "Chủ doanh nghiệp",
  staff: "Nhân viên CSKH",
  customer: "Khách hàng",
};

export function getUserRoleLabel(role?: string | null): string {
  const key = normalizeLower(role);
  if (!key) return "Thành viên";
  return USER_ROLE_LABELS[key] ?? "Thành viên";
}

/** Resolved portal document index statuses (PortalIndexStatus). */
export const DOCUMENT_INDEX_STATUS_LABELS: Record<string, string> = {
  indexed: "Đã index",
  indexing: "Đang index",
  pending: "Chờ xử lý",
  failed: "Lỗi index",
  retracted: "Đã thu hồi",
  deleted: "Đã xóa",
};

export function getDocumentIndexStatusLabel(status?: string | null): string {
  const key = normalizeLower(status);
  if (!key) return "Không xác định";
  return DOCUMENT_INDEX_STATUS_LABELS[key] ?? "Không xác định";
}

/** Backend document manifest lifecycle states (DocumentState). */
export const DOCUMENT_STATE_LABELS: Record<string, string> = {
  NONE: "Chưa khởi tạo",
  STORED: "Đã lưu trữ",
  ACTIVE: "Đang hoạt động",
  RETRACTED: "Đã thu hồi",
  DELETED: "Đã xóa",
};

export function getDocumentStateLabel(state?: string | null): string {
  const key = normalizeUpper(state);
  if (!key) return "Không xác định";
  return DOCUMENT_STATE_LABELS[key] ?? "Không xác định";
}

/** Document version row statuses rendered in DocumentDetailDrawer. */
export const VERSION_STATUS_LABELS: Record<string, string> = {
  active: "Đang áp dụng",
  retracted: "Đã thu hồi",
  deleted: "Đã xóa",
  failed: "Lỗi xử lý",
  pending: "Chờ xử lý",
  superseded: "Phiên bản cũ",
};

export function getVersionStatusLabel(status?: string | null): string {
  const key = normalizeLower(status);
  if (!key) return "Không xác định";
  return VERSION_STATUS_LABELS[key] ?? "Không xác định";
}

/** Document audit trail events (AuditEventType). */
export const AUDIT_EVENT_LABELS: Record<string, string> = {
  ingest: "Tải lên",
  index: "Lập chỉ mục",
  index_failed: "Lỗi lập chỉ mục",
  rollback: "Khôi phục phiên bản",
  retract: "Thu hồi",
  delete: "Xóa tài liệu",
  update_metadata: "Cập nhật thông tin",
};

export function getAuditEventLabel(event?: string | null): string {
  const key = normalizeLower(event);
  if (!key) return "Sự kiện hệ thống";
  return AUDIT_EVENT_LABELS[key] ?? "Sự kiện hệ thống";
}

/** Knowledge retrieval methods (KnowledgeQueryMethod). */
export const RETRIEVAL_METHOD_LABELS: Record<string, string> = {
  hybrid: "Kết hợp (ngữ nghĩa + từ khóa)",
  dense: "Theo ngữ nghĩa",
  sparse: "Theo từ khóa",
};

/** Knowledge retrieval task prompt templates (KnowledgeQueryTask). */
export const RETRIEVAL_TASK_LABELS: Record<string, string> = {
  search: "Tìm kiếm tài liệu (search)",
  qa: "Hỏi đáp (qa)",
  factchecking: "Kiểm chứng thông tin (factchecking)",
  classification: "Phân loại (classification)",
  clustering: "Phân nhóm (clustering)",
  similarity: "Độ tương đồng ngữ nghĩa (similarity)",
};

export function getRetrievalMethodLabel(method?: string | null): string {
  const key = normalizeLower(method);
  if (!key) return "Tìm kiếm mặc định";
  return RETRIEVAL_METHOD_LABELS[key] ?? "Tìm kiếm mặc định";
}

/** Business API tool availability states. */
export const API_TOOL_STATE_LABELS: Record<string, string> = {
  enabled: "Đang bật",
  disabled: "Chưa hỗ trợ",
  not_implemented: "Chưa hỗ trợ",
  not_connected: "Chưa kết nối",
  not_synced: "Chưa đồng bộ",
  not_declared: "Chưa hỗ trợ",
};

export function getApiToolStateLabel(state?: boolean | string | null): string {
  if (typeof state === "boolean") {
    return state ? API_TOOL_STATE_LABELS.enabled : API_TOOL_STATE_LABELS.disabled;
  }
  const key = normalizeLower(state);
  if (!key) return "Chưa hỗ trợ";
  return API_TOOL_STATE_LABELS[key] ?? "Chưa hỗ trợ";
}

/** Trace run statuses (backend TraceStatus: services/trace_explorer.py). */
export type RunStatusTone = "ok" | "warn" | "fail";

export interface RunStatusMeta {
  label: string;
  tone: RunStatusTone;
}

export const RUN_STATUS_META: Record<RunStatus, RunStatusMeta> = {
  success: { label: "Thành công", tone: "ok" },
  error: { label: "Lỗi", tone: "fail" },
  flagged: { label: "Cần kiểm tra", tone: "warn" },
  degraded: { label: "Suy giảm", tone: "warn" },
  pending_review: { label: "Chờ nhân viên duyệt", tone: "warn" },
};

export function getRunStatusMeta(status?: string | null): RunStatusMeta {
  const key = normalizeLower(status) as RunStatus;
  return RUN_STATUS_META[key] ?? RUN_STATUS_META.pending_review;
}

/** Trace tool execution result statuses. */
export const TOOL_RESULT_STATUS_LABELS: Record<string, string> = {
  ok: "Thành công",
  success: "Thành công",
  done: "Hoàn tất",
  sent: "Đã gửi",
  confirmation_required: "Chờ xác nhận",
  pending_approval: "Chờ duyệt",
  error: "Lỗi",
  failed: "Lỗi",
  api_unavailable: "Hệ thống tạm gián đoạn",
  not_found: "Không tìm thấy",
  invalid_args: "Tham số không hợp lệ",
  timeout: "Quá thời gian phản hồi",
  rate_limited: "Quá giới hạn truy cập",
};

export function getToolResultStatusLabel(
  status?: string | null,
  failed?: boolean
): string {
  const key = normalizeLower(status);
  if (key && TOOL_RESULT_STATUS_LABELS[key]) {
    return TOOL_RESULT_STATUS_LABELS[key];
  }
  return failed ? "Lỗi" : "Đã xử lý";
}

/** Staff review intents & trigger slugs (backend Intent + ReviewTrigger). */
export const REVIEW_INTENT_LABELS: Record<string, string> = {
  faq: "Câu hỏi thường gặp",
  pricing: "Hỏi giá",
  product_catalog: "Danh mục sản phẩm",
  order_status: "Tra cứu đơn hàng",
  order_create: "Đặt đơn hàng",
  booking: "Đặt lịch hẹn",
  reschedule_cancel: "Đổi / hủy lịch",
  complaint: "Khiếu nại",
  refund_return: "Hoàn tiền / đổi trả",
  discount_request: "Yêu cầu ưu đãi",
  human_request: "Yêu cầu gặp nhân viên",
  chitchat: "Trò chuyện chung",
  out_of_scope: "Ngoài phạm vi hỗ trợ",
  angry: "Khách bức xúc",
  ungrounded_facts: "Dữ liệu chưa khớp hệ thống",
};

export function getReviewIntentLabel(intent?: string | null): string {
  const key = normalizeLower(intent);
  if (!key) return "Yêu cầu khác";
  return REVIEW_INTENT_LABELS[key] ?? "Yêu cầu khác";
}

/**
 * Formats a review reason: maps known backend enum slugs to Vietnamese labels
 * while preserving already human-readable Vietnamese sentences.
 */
export function getReviewReasonLabel(reason?: string | null): string {
  const trimmed = (reason ?? "").trim();
  if (!trimmed) return "Cần nhân viên kiểm tra";
  const mapped = REVIEW_INTENT_LABELS[trimmed.toLowerCase()];
  if (mapped) return mapped;
  return trimmed;
}

export function getReviewStatusLabel(status?: string | null): string {
  const key = normalizeLower(status);
  if (!key) return "Đang xử lý";
  return REVIEW_STATUS_LABELS[key] ?? "Đang xử lý";
}

export function getReviewVerdictLabel(verdict?: string | null): string {
  const key = normalizeLower(verdict);
  if (!key) return "Đã kiểm tra";
  return REVIEW_VERDICT_LABELS[key] ?? "Đã kiểm tra";
}
