/** Hàng đợi nhân viên duyệt câu trả lời (backend: /api/staff/reviews) */

export type ReviewStatus = "pending" | "approved" | "edited" | "rejected";
export type ReviewDecision = "approve" | "edit" | "reject";

export interface StaffReviewCitation {
  index?: number;
  doc_id?: string;
  title?: string;
  section?: string;
  quote?: string;
  source_url?: string | null;
  show_quote?: boolean;
}

export interface StaffReview {
  review_id: string;
  session_id: string;
  run_id: string;
  customer_message: string;
  draft_reply: string;
  reason: string;
  intent: string;
  status: ReviewStatus;
  final_reply: string;
  staff_note: string;
  created_at: string;
  decided_at: string;
  delivered: boolean;
  citations?: StaffReviewCitation[];
}

export interface ReviewCountResponse {
  pending: number;
  total: number;
}

export interface ReviewListOptions {
  limit?: number;
  offset?: number;
  ifNoneMatch?: string | null;
}

export interface ReviewListResult {
  notModified: boolean;
  items: StaffReview[];
  total: number;
  pendingCount: number;
  etag: string | null;
}

export interface StaffReviewEvent {
  type: "snapshot" | "review_created" | "review_decided";
  workspace_id: string;
  pending: number;
  total: number;
  review_id?: string;
  status?: ReviewStatus;
  at?: string;
}

export interface SubscribeStaffReviewEventsOptions {
  signal?: AbortSignal;
  onOpen?: () => void;
  onError?: (err: unknown) => void;
}
