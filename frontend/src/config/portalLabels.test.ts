import { describe, expect, it } from "vitest";
import {
  API_TOOL_STATE_LABELS,
  AUDIT_EVENT_LABELS,
  DOCUMENT_INDEX_STATUS_LABELS,
  DOCUMENT_STATE_LABELS,
  RETRIEVAL_METHOD_LABELS,
  REVIEW_INTENT_LABELS,
  REVIEW_STATUS_LABELS,
  REVIEW_VERDICT_LABELS,
  RUN_STATUS_META,
  TOOL_RESULT_STATUS_LABELS,
  USE_CASE_LABELS,
  USER_ROLE_LABELS,
  VERSION_STATUS_LABELS,
  getApiToolStateLabel,
  getAuditEventLabel,
  getDocumentIndexStatusLabel,
  getDocumentStateLabel,
  getRetrievalMethodLabel,
  getReviewIntentLabel,
  getReviewReasonLabel,
  getReviewStatusLabel,
  getReviewVerdictLabel,
  getRunStatusMeta,
  getToolResultStatusLabel,
  getUseCaseLabel,
  getUserRoleLabel,
  getVersionStatusLabel,
} from "./portalLabels";

describe("portalLabels", () => {
  it("maps known user roles and falls back safely for unknown values", () => {
    expect(getUserRoleLabel("owner")).toBe(USER_ROLE_LABELS.owner);
    expect(getUserRoleLabel("STAFF")).toBe("Nhân viên CSKH");
    expect(getUserRoleLabel("customer")).toBe("Khách hàng");
    expect(getUserRoleLabel("superadmin")).toBe("Thành viên");
    expect(getUserRoleLabel(null)).toBe("Thành viên");
    expect(getUserRoleLabel("")).toBe("Thành viên");
  });

  it("maps document index statuses and manifest states with safe fallbacks", () => {
    for (const [key, label] of Object.entries(DOCUMENT_INDEX_STATUS_LABELS)) {
      expect(getDocumentIndexStatusLabel(key)).toBe(label);
    }
    expect(getDocumentIndexStatusLabel("INDEXED")).toBe("Đã index");
    expect(getDocumentIndexStatusLabel("unknown_status")).toBe("Không xác định");
    expect(getDocumentIndexStatusLabel(undefined)).toBe("Không xác định");

    for (const [key, label] of Object.entries(DOCUMENT_STATE_LABELS)) {
      expect(getDocumentStateLabel(key)).toBe(label);
    }
    expect(getDocumentStateLabel("active")).toBe("Đang hoạt động");
    expect(getDocumentStateLabel("MYSTERY_STATE")).toBe("Không xác định");
  });

  it("maps version statuses and audit events with safe fallbacks", () => {
    for (const [key, label] of Object.entries(VERSION_STATUS_LABELS)) {
      expect(getVersionStatusLabel(key)).toBe(label);
    }
    expect(getVersionStatusLabel("unknown_ver")).toBe("Không xác định");

    for (const [key, label] of Object.entries(AUDIT_EVENT_LABELS)) {
      expect(getAuditEventLabel(key)).toBe(label);
    }
    expect(getAuditEventLabel("INDEX_FAILED")).toBe("Lỗi lập chỉ mục");
    expect(getAuditEventLabel("custom_event")).toBe("Sự kiện hệ thống");
    expect(getAuditEventLabel(null)).toBe("Sự kiện hệ thống");
  });

  it("maps retrieval methods, API tool states, and tool result statuses", () => {
    for (const [key, label] of Object.entries(RETRIEVAL_METHOD_LABELS)) {
      expect(getRetrievalMethodLabel(key)).toBe(label);
    }
    expect(getRetrievalMethodLabel("bm25_v2")).toBe("Tìm kiếm mặc định");

    expect(getApiToolStateLabel(true)).toBe(API_TOOL_STATE_LABELS.enabled);
    expect(getApiToolStateLabel(false)).toBe("Chưa hỗ trợ");
    expect(getApiToolStateLabel("not_connected")).toBe("Chưa kết nối");
    expect(getApiToolStateLabel("unknown")).toBe("Chưa hỗ trợ");

    for (const [key, label] of Object.entries(TOOL_RESULT_STATUS_LABELS)) {
      expect(getToolResultStatusLabel(key)).toBe(label);
    }
    expect(getToolResultStatusLabel("sent")).toBe("Đã gửi");
    expect(getToolResultStatusLabel("weird_code", true)).toBe("Lỗi");
    expect(getToolResultStatusLabel("weird_code", false)).toBe("Đã xử lý");
  });

  it("maps all five RunStatus values with Vietnamese labels and tones", () => {
    expect(getRunStatusMeta("success")).toEqual({ label: "Thành công", tone: "ok" });
    expect(getRunStatusMeta("error")).toEqual({ label: "Lỗi", tone: "fail" });
    expect(getRunStatusMeta("flagged")).toEqual({ label: "Cần kiểm tra", tone: "warn" });
    expect(getRunStatusMeta("degraded")).toEqual({ label: "Suy giảm", tone: "warn" });
    expect(getRunStatusMeta("pending_review")).toEqual({ label: "Chờ nhân viên duyệt", tone: "warn" });
    expect(Object.keys(RUN_STATUS_META)).toHaveLength(5);
    expect(getRunStatusMeta("UNKNOWN")).toEqual(RUN_STATUS_META.pending_review);
    expect(getRunStatusMeta(null)).toEqual(RUN_STATUS_META.pending_review);
  });

  it("maps review intents, reasons, statuses, and verdicts with safe fallbacks", () => {
    for (const [key, label] of Object.entries(REVIEW_INTENT_LABELS)) {
      expect(getReviewIntentLabel(key)).toBe(label);
    }
    expect(getReviewIntentLabel("COMPLAINT")).toBe("Khiếu nại");
    expect(getReviewIntentLabel("unknown_intent")).toBe("Yêu cầu khác");
    expect(getReviewIntentLabel("")).toBe("Yêu cầu khác");

    expect(getReviewReasonLabel("complaint")).toBe("Khiếu nại");
    expect(getReviewReasonLabel("Khách cần xác nhận đơn gấp")).toBe("Khách cần xác nhận đơn gấp");
    expect(getReviewReasonLabel(null)).toBe("Cần nhân viên kiểm tra");

    expect(getReviewStatusLabel("pending")).toBe(REVIEW_STATUS_LABELS.pending);
    expect(getReviewStatusLabel("unknown")).toBe("Đang xử lý");

    expect(getReviewVerdictLabel("revise")).toBe(REVIEW_VERDICT_LABELS.revise);
    expect(getReviewVerdictLabel("unknown")).toBe("Đã kiểm tra");
  });

  it("re-exports shared maps from labels.ts without duplication", () => {
    expect(USE_CASE_LABELS["UC-01"]).toBe("Phân loại yêu cầu");
    expect(getUseCaseLabel("UC-02")).toBe("Trả lời câu hỏi thường gặp");
  });
});
