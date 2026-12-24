"use client";
import { ChevronLeft, ChevronRight, RefreshCw } from "lucide-react";

import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { EmptyState } from "@/components/ui/EmptyState";
import { Spinner } from "@/components/ui/Spinner";
import { Button } from "@/components/ui/Button";
import { TechnicalDetailsDisclosure } from "@/components/ui/TechnicalDetailsDisclosure";
import {
  getReviewIntentLabel,
  getReviewReasonLabel,
  getReviewStatusLabel,
} from "@/config/portalLabels";
import { staffReviewService } from "@/services/staffReviewService";
import { ReviewDecision, ReviewStatus, StaffReview } from "@/types/staffReview";
import { cn } from "@/utils";

export interface StaffReviewsPanelProps {
  workspaceId: string;
  onNotify?: (tone: "success" | "error", message: string) => void;
  onPendingCountChange?: (count: number) => void;
  emptyAction?: React.ReactNode;
}

type ReviewFilter = "pending" | "all";

const STATUS_STYLE: Record<ReviewStatus, string> = {
  pending: "border-status-high/30 bg-status-high/10 text-status-high",
  approved: "border-status-success/30 bg-status-success/10 text-status-success",
  edited: "border-accent/30 bg-accent-soft text-accent-ink",
  rejected: "border-status-urgent/30 bg-status-urgent/10 text-status-urgent",
};

const CARD = "overflow-hidden rounded-xl border border-edgeHair bg-surface shadow-card";

const FILTERS: { id: ReviewFilter; label: string }[] = [
  { id: "pending", label: "Chờ duyệt" },
  { id: "all", label: "Tất cả" },
];

const PAGE_SIZE = 10;

/**
 * Staff review queue: reads, edits or rejects an agent's draft reply before it
 * reaches the customer. Lives inside the unified Staff Console (`/staff/inbox`),
 * so it owns no chrome (no header, no auth gate) and only scrolls its own pane.
 */
export function StaffReviewsPanel({
  workspaceId,
  onNotify,
  onPendingCountChange,
  emptyAction,
}: StaffReviewsPanelProps) {
  const [tab, setTab] = useState<ReviewFilter>("pending");
  const [page, setPage] = useState(1);
  const [items, setItems] = useState<StaffReview[]>([]);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const baseId = useId();

  // Guards against a stale response landing after a workspace/tab switch.
  const reqSeqRef = useRef(0);

  const status: ReviewStatus | "" = tab === "pending" ? "pending" : "";

  const load = useCallback(async () => {
    const seq = ++reqSeqRef.current;
    setError(null);
    try {
      const list = await staffReviewService.list(workspaceId, status);
      if (seq !== reqSeqRef.current) return;
      setItems(list);
      setDrafts((prev) => {
        const next = { ...prev };
        for (const r of list) if (next[r.review_id] === undefined) next[r.review_id] = r.draft_reply;
        return next;
      });
      onPendingCountChange?.(
        status === "pending"
          ? list.length
          : list.filter((r) => r.status === "pending").length
      );
    } catch (err: unknown) {
      if (seq !== reqSeqRef.current) return;
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (seq === reqSeqRef.current) setIsLoading(false);
    }
  }, [workspaceId, status, onPendingCountChange]);

  // Reset everything when the workspace or filter changes, then load + poll.
  useEffect(() => {
    reqSeqRef.current += 1;
    setPage(1);
    setItems([]);
    setDrafts({});
    setError(null);
    setIsLoading(true);
    void load();
    const timer = setInterval(() => void load(), 5000);
    return () => clearInterval(timer);
  }, [load]);

  const totalPages = Math.max(1, Math.ceil(items.length / PAGE_SIZE));
  const currentPage = Math.min(page, totalPages);
  const pageStart = (currentPage - 1) * PAGE_SIZE;
  const visibleItems = useMemo(
    () => items.slice(pageStart, pageStart + PAGE_SIZE),
    [items, pageStart]
  );

  const decide = async (review: StaffReview, decision: ReviewDecision) => {
    const text = drafts[review.review_id] ?? review.draft_reply;
    // Nội dung đã đổi khác bản nháp thì "Duyệt" được hiểu là gửi bản đã sửa
    const changed = text.trim() !== review.draft_reply.trim();
    const effective: ReviewDecision = decision === "approve" && changed ? "edit" : decision;
    // Từ chối: chỉ gửi kèm nội dung khi nhân viên đã tự viết lại, không bao giờ gửi bản nháp bị từ chối
    const reply = effective === "edit" || (effective === "reject" && changed) ? text : undefined;

    setBusy(review.review_id);
    setError(null);
    try {
      await staffReviewService.decide(workspaceId, review.review_id, effective, reply);
      onNotify?.(
        "success",
        effective === "reject"
          ? "Đã từ chối bản nháp."
          : effective === "edit"
          ? "Đã gửi phản hồi đã chỉnh sửa cho khách."
          : "Đã duyệt và gửi phản hồi cho khách."
      );
      await load();
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : String(err);
      setError(message);
      onNotify?.("error", message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="bizcare-scroll min-h-0 flex-1 overflow-y-auto [scrollbar-gutter:stable]">
      <div className="mx-auto w-full max-w-5xl px-5 py-6 sm:px-6">
        {/* Panel header */}
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-[15px] font-semibold tracking-tight text-ink">Duyệt phản hồi</h1>
            <p className="mt-0.5 text-xs text-ink-soft">
              Đọc, sửa hoặc từ chối câu trả lời của agent trước khi gửi khách.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <div
              className="inline-flex items-center rounded-lg border border-edgeHair bg-surface-subtle p-0.5 text-xs"
              role="group"
              aria-label="Lọc trạng thái duyệt"
            >
              {FILTERS.map((filter) => {
                const active = tab === filter.id;
                return (
                  <button
                    key={filter.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setTab(filter.id)}
                    className={cn(
                      "cursor-pointer rounded-md px-2.5 py-1 font-medium motion-safe:transition-colors motion-safe:duration-150 bizcare-focus",
                      active ? "bg-surface text-ink shadow-lift" : "text-ink-mute hover:text-ink"
                    )}
                  >
                    {filter.label}
                  </button>
                );
              })}
            </div>
            <Button variant="ghost" size="sm" onClick={() => void load()}>
              <span className="inline-flex items-center gap-1.5">
                <RefreshCw className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
                Làm mới
              </span>
            </Button>
          </div>
        </div>

        {/* Compact 3-step workflow banner */}
        <div className="mb-5 flex flex-wrap items-center gap-2 rounded-xl border border-edgeHair bg-surface-subtle/60 px-4 py-2.5 text-[11px] text-ink-soft">
          <span className="flex items-center gap-2">
            <span className="flex h-5 w-5 items-center justify-center rounded-full bg-accent-soft text-[10px] font-bold text-accent-ink">
              1
            </span>
            Agent soạn nháp
          </span>
          <span className="h-px w-4 bg-edgeHair" aria-hidden="true" />
          <span className="flex items-center gap-2 font-semibold text-ink">
            <span className="flex h-5 w-5 items-center justify-center rounded-full bg-accent-soft text-[10px] font-bold text-accent-ink">
              2
            </span>
            Bạn duyệt
          </span>
          <span className="h-px w-4 bg-edgeHair" aria-hidden="true" />
          <span className="flex items-center gap-2">
            <span className="flex h-5 w-5 items-center justify-center rounded-full bg-accent-soft text-[10px] font-bold text-accent-ink">
              3
            </span>
            Khách nhận
          </span>
        </div>

        {error && (
          <p
            role="alert"
            className="mb-4 rounded-xl border border-status-urgent/30 bg-status-urgent/[0.08] px-3.5 py-2.5 text-xs text-status-urgent"
          >
            {error}
          </p>
        )}

        {isLoading ? (
          <div className="flex items-center justify-center py-16">
            <div
              role="status"
              aria-live="polite"
              className="flex items-center gap-2 rounded-xl border border-edgeHair bg-surface px-4 py-3 text-xs font-medium text-ink-soft shadow-card"
            >
              <Spinner size="sm" decorative />
              Đang tải hàng đợi duyệt...
            </div>
          </div>
        ) : items.length === 0 ? (
          <EmptyState
            title={
              tab === "pending"
                ? "Không có câu trả lời nào đang chờ duyệt."
                : "Chưa có lịch sử duyệt phản hồi nào."
            }
            hint={
              tab === "pending"
                ? "Khi agent soạn xong một câu trả lời cần người kiểm tra, yêu cầu sẽ xuất hiện ở đây. Bạn có thể chuyển sang tab Tất cả để xem lịch sử."
                : "Mọi lần duyệt, sửa hoặc từ chối của nhân viên sẽ được lưu lại tại đây."
            }
            action={
              emptyAction ??
              (tab === "pending" ? (
                <Button variant="outline" size="sm" onClick={() => setTab("all")}>
                  Xem lịch sử duyệt →
                </Button>
              ) : undefined)
            }
            className="rounded-xl border border-edgeHair bg-surface shadow-card"
          />
        ) : (
          <section className="space-y-4">
            {visibleItems.map((r, index) => {
              const pending = r.status === "pending";
              const safeReviewId = r.review_id.replace(/\s+/g, "-");
              const draftId = `${baseId}-draft-${safeReviewId}`;
              const hintId = `${baseId}-hint-${safeReviewId}`;
              const reasonLabel = getReviewReasonLabel(r.reason);
              const intentLabel = r.intent ? getReviewIntentLabel(r.intent) : null;
              return (
                <article key={r.review_id} className={CARD}>
                  <div className="flex flex-wrap items-center gap-2 border-b border-edgeHair px-5 py-3">
                    <span className="text-xs font-semibold text-ink">
                      Yêu cầu duyệt #{pageStart + index + 1}
                    </span>
                    <span className="rounded-full border border-status-high/30 bg-status-high/10 px-2 py-0.5 text-[10px] font-semibold text-status-high">
                      {reasonLabel}
                    </span>
                    {intentLabel && intentLabel !== reasonLabel && (
                      <span className="rounded-full border border-edgeHair bg-surface-subtle px-2 py-0.5 text-[10px] font-medium text-ink-soft">
                        {intentLabel}
                      </span>
                    )}
                    <span
                      className={`ml-auto rounded-full border px-2.5 py-0.5 text-[10px] font-semibold ${STATUS_STYLE[r.status]}`}
                    >
                      {getReviewStatusLabel(r.status)}
                    </span>
                  </div>

                  <div className="grid gap-4 p-5">
                    <div className="rounded-lg border border-edgeHair/70 bg-surface-subtle/60 px-3.5 py-2.5">
                      <p className="text-[10px] font-semibold uppercase tracking-wide text-ink-mute">
                        Khách nhắn
                      </p>
                      <p className="mt-1 whitespace-pre-wrap text-sm leading-relaxed text-ink">
                        {r.customer_message}
                      </p>
                    </div>

                    <TechnicalDetailsDisclosure>
                      <dl className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                        <div>
                          <dt className="text-ink-mute">Mã yêu cầu duyệt (review_id)</dt>
                          <dd className="break-all font-mono text-ink">{r.review_id}</dd>
                        </div>
                        <div>
                          <dt className="text-ink-mute">Mã phiên hội thoại (session_id)</dt>
                          <dd className="break-all font-mono text-ink">{r.session_id}</dd>
                        </div>
                        {r.run_id && (
                          <div>
                            <dt className="text-ink-mute">Mã lượt xử lý (run_id)</dt>
                            <dd className="break-all font-mono text-ink">{r.run_id}</dd>
                          </div>
                        )}
                        {r.intent && (
                          <div>
                            <dt className="text-ink-mute">Mã ý định (intent)</dt>
                            <dd className="font-mono text-ink">{r.intent}</dd>
                          </div>
                        )}
                      </dl>
                    </TechnicalDetailsDisclosure>

                    <div>
                      <div className="flex flex-wrap items-center justify-between gap-1">
                        {pending ? (
                          <label
                            htmlFor={draftId}
                            className="text-[10px] font-semibold uppercase tracking-wide text-ink-mute"
                          >
                            Bản nháp của agent
                          </label>
                        ) : (
                          <p className="text-[10px] font-semibold uppercase tracking-wide text-ink-mute">
                            Đã gửi khách
                          </p>
                        )}
                        {pending && (
                          <p id={hintId} className="text-[10px] text-ink-mute">
                            Sửa trực tiếp nếu cần
                          </p>
                        )}
                      </div>
                      {pending ? (
                        <textarea
                          id={draftId}
                          aria-describedby={hintId}
                          value={drafts[r.review_id] ?? r.draft_reply}
                          onChange={(e) =>
                            setDrafts((prev) => ({ ...prev, [r.review_id]: e.target.value }))
                          }
                          rows={5}
                          className="mt-1.5 w-full resize-y rounded-lg border border-edgeControl bg-surface p-3 text-sm leading-relaxed text-ink motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 hover:border-ink-soft focus-visible:border-accent bizcare-focus"
                        />
                      ) : (
                        <p className="mt-1.5 whitespace-pre-wrap rounded-lg border border-edgeHair bg-surface-subtle/60 p-3 text-sm leading-relaxed text-ink-soft">
                          {r.final_reply}
                        </p>
                      )}
                    </div>

                    {pending && (
                      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-edgeHair pt-3">
                        <p className="max-w-md text-[10px] leading-relaxed text-ink-mute">
                          Duyệt gửi nguyên bản; nếu bạn sửa nội dung, hệ thống sẽ gửi bản đã sửa.
                        </p>
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            disabled={busy === r.review_id}
                            onClick={() => decide(r, "reject")}
                            title="Không gửi bản nháp; khách nhận câu báo nhân viên sẽ liên hệ trực tiếp"
                            className="cursor-pointer rounded-lg border border-edgeHair bg-surface px-3.5 py-1.5 text-[11px] font-semibold text-ink-soft motion-safe:transition-colors hover:border-status-urgent/40 hover:text-status-urgent disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            Từ chối
                          </button>
                          <button
                            type="button"
                            disabled={busy === r.review_id}
                            onClick={() => decide(r, "approve")}
                            className="cursor-pointer rounded-lg bg-accent px-4 py-1.5 text-[11px] font-semibold text-[color:var(--on-accent)] shadow-sm motion-safe:transition-[background-color,box-shadow] motion-safe:duration-150 hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            {busy === r.review_id ? "Đang gửi..." : "Duyệt & gửi"}
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                </article>
              );
            })}

            {totalPages > 1 && (
              <nav
                aria-label="Phân trang danh sách duyệt phản hồi"
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-edgeHair bg-surface px-4 py-2.5 text-xs text-ink-soft"
              >
                <span className="tabular-nums">
                  Hiển thị {pageStart + 1}–{Math.min(pageStart + PAGE_SIZE, items.length)} / {items.length} mục
                </span>
                <div className="flex items-center gap-1.5">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={currentPage <= 1}
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                  >
                    <span className="inline-flex items-center gap-1">
                      <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                      Trước
                    </span>
                  </Button>
                  <span className="px-2 font-medium tabular-nums text-ink">
                    Trang {currentPage} / {totalPages}
                  </span>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={currentPage >= totalPages}
                    onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  >
                    <span className="inline-flex items-center gap-1">
                      Sau
                      <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                    </span>
                  </Button>
                </div>
              </nav>
            )}
          </section>
        )}
      </div>
    </div>
  );
}
