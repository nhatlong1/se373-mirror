"use client";

import {
  CheckCircle2,
  Clock,
  ExternalLink,
  FileText,
  Pencil,
} from "lucide-react";
import React, { useId, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { TechnicalDetailsDisclosure } from "@/components/ui/TechnicalDetailsDisclosure";
import {
  getReviewIntentLabel,
  getReviewReasonLabel,
  getReviewStatusLabel,
} from "@/config/portalLabels";
import {
  ReviewDecision,
  ReviewStatus,
  StaffReview,
  StaffReviewCitation,
} from "@/types/staffReview";
import { ConversationContextPanel } from "./ConversationContextPanel";

export interface StaffReviewCardProps {
  review: StaffReview;
  workspaceId: string;
  displayNumber: number;
  isBusy: boolean;
  onDecide: (
    review: StaffReview,
    decision: ReviewDecision,
    draftText: string,
    noteText: string
  ) => Promise<boolean>;
}

const STATUS_BADGE_VARIANT: Record<
  ReviewStatus,
  "warning" | "success" | "info" | "danger"
> = {
  pending: "warning",
  approved: "success",
  edited: "info",
  rejected: "danger",
};

const CARD = "overflow-hidden rounded-xl border border-edgeHair bg-surface shadow-card";

function isSafeExternalUrl(url: string | null | undefined): url is string {
  if (!url) return false;
  return /^https?:\/\/\S+$/i.test(url.trim());
}

function formatWaitDuration(createdAt: string, decidedAt?: string): string {
  const created = new Date(createdAt);
  if (Number.isNaN(created.getTime())) return "Chờ —";
  const end = decidedAt ? new Date(decidedAt) : new Date();
  const endMs = Number.isNaN(end.getTime()) ? Date.now() : end.getTime();
  const diffMs = Math.max(0, endMs - created.getTime());
  const mins = Math.floor(diffMs / 60_000);
  if (mins < 1) return "Chờ vừa xong";
  if (mins < 60) return `Chờ ${mins} phút`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `Chờ ${hours} giờ`;
  const days = Math.floor(hours / 24);
  return `Chờ ${days} ngày`;
}

function formatDecidedAt(iso: string): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  const now = new Date();
  const isSameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate();
  if (isSameDay) {
    return date.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" });
  }
  return date.toLocaleString("vi-VN", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatFullTimestamp(iso: string): string | undefined {
  if (!iso) return undefined;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return undefined;
  return date.toLocaleString("vi-VN", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * Memoized staff review card that owns its own reply draft and internal note
 * state so typing in one card never rerenders the parent queue or sibling cards.
 */
export const StaffReviewCard = React.memo(function StaffReviewCard({
  review: r,
  workspaceId,
  displayNumber,
  isBusy,
  onDecide,
}: StaffReviewCardProps) {
  const [draft, setDraft] = useState(r.draft_reply);
  const [note, setNote] = useState("");
  const baseId = useId();

  const pending = r.status === "pending";
  const safeReviewId = r.review_id.replace(/\s+/g, "-");
  const draftId = `${baseId}-draft-${safeReviewId}`;
  const hintId = `${baseId}-hint-${safeReviewId}`;
  const noteId = `${baseId}-note-${safeReviewId}`;
  const isDirty = pending && draft.trim() !== r.draft_reply.trim();
  const waitLabel = formatWaitDuration(r.created_at, pending ? undefined : r.decided_at);
  const decidedLabel = !pending ? formatDecidedAt(r.decided_at) : null;
  const reasonLabel = getReviewReasonLabel(r.reason);
  const intentLabel = r.intent ? getReviewIntentLabel(r.intent) : null;
  const citations: StaffReviewCitation[] = r.citations ?? [];

  const handleDecide = async (decision: ReviewDecision) => {
    const succeeded = await onDecide(r, decision, draft, note);
    if (succeeded) {
      setNote("");
    }
  };

  return (
    <article className={CARD}>
      {/* Top metadata bar */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-edgeHair px-5 py-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-semibold text-ink">
            Yêu cầu duyệt #{displayNumber}
          </span>
          <Badge variant="warning">{reasonLabel}</Badge>
          {intentLabel && intentLabel !== reasonLabel && (
            <Badge variant="neutral">{intentLabel}</Badge>
          )}
          <span
            title={formatFullTimestamp(r.created_at)}
            className="inline-flex items-center gap-1 text-[11px] font-medium tabular-nums text-ink-soft"
          >
            <Clock className="h-3.5 w-3.5 text-ink-mute" strokeWidth={1.8} aria-hidden="true" />
            {waitLabel}
          </span>
          <Badge variant={r.delivered ? "info" : "neutral"}>
            {r.delivered && (
              <CheckCircle2 className="h-3 w-3 shrink-0" strokeWidth={2} aria-hidden="true" />
            )}
            {r.delivered ? "Đã gửi khách" : "Chưa gửi khách"}
          </Badge>
        </div>

        <div className="flex items-center gap-2">
          {decidedLabel && (
            <span
              title={formatFullTimestamp(r.decided_at)}
              className="font-mono text-[11px] tabular-nums text-ink-mute"
            >
              Duyệt lúc {decidedLabel}
            </span>
          )}
          <Badge variant={STATUS_BADGE_VARIANT[r.status]}>
            {getReviewStatusLabel(r.status)}
          </Badge>
        </div>
      </div>

      {/* Card body */}
      <div className="grid gap-4 p-5">
        {/* Collapsible conversation context */}
        <ConversationContextPanel
          workspaceId={workspaceId}
          sessionId={r.session_id}
        />

        {/* Current customer message */}
        <div className="rounded-r-lg border border-edgeHair/70 border-l-2 border-l-accent bg-accent-soft/25 px-3.5 py-2.5">
          <p className="text-[10.5px] font-semibold uppercase tracking-wide text-accent-ink">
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

        {/* Agent draft / final reply */}
        <div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            {pending ? (
              <label
                htmlFor={draftId}
                className="text-[11px] font-semibold uppercase tracking-wide text-ink-soft"
              >
                Bản nháp của agent
              </label>
            ) : (
              <p className="text-[11px] font-semibold uppercase tracking-wide text-ink-mute">
                Nội dung phản hồi
              </p>
            )}
            {pending && (
              <div className="flex items-center gap-2">
                {isDirty && (
                  <Badge variant="info">
                    <Pencil className="h-3 w-3" strokeWidth={2} aria-hidden="true" />
                    Đã chỉnh sửa
                  </Badge>
                )}
                <p id={hintId} className="text-[10.5px] text-ink-mute">
                  Sửa trực tiếp nếu cần
                </p>
              </div>
            )}
          </div>
          {pending ? (
            <textarea
              id={draftId}
              aria-describedby={hintId}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              rows={4}
              className="mt-1.5 w-full resize-y rounded-lg border border-edgeControl bg-surface p-3 text-sm leading-relaxed text-ink motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 hover:border-ink-soft focus-visible:border-accent bizcare-focus"
            />
          ) : (
            <p className="mt-1.5 whitespace-pre-wrap rounded-lg border border-edgeHair bg-surface-subtle/60 p-3 text-sm leading-relaxed text-ink-soft">
              {r.final_reply || "—"}
            </p>
          )}
        </div>

        {/* Grounded citations */}
        {citations.length > 0 && (
          <div className="rounded-lg border border-edgeHair bg-surface-subtle/50 px-3.5 py-2.5">
            <p className="text-[10.5px] font-semibold uppercase tracking-wide text-ink-mute">
              Nguồn tham khảo ({citations.length})
            </p>
            <ul className="mt-2 space-y-2">
              {citations.map((citation, cIdx) => {
                const displayIndex = citation.index ?? cIdx + 1;
                const label =
                  citation.title?.trim() ||
                  citation.doc_id?.trim() ||
                  `Tài liệu #${displayIndex}`;
                const hasSafeUrl = isSafeExternalUrl(citation.source_url);
                const quoteText =
                  citation.show_quote !== false ? citation.quote?.trim() : "";

                return (
                  <li
                    key={`${r.review_id}-cit-${citation.doc_id ?? cIdx}-${displayIndex}`}
                    className="rounded-lg border border-edgeHair/80 bg-surface px-3 py-2 text-xs text-ink"
                  >
                    <div className="flex min-w-0 items-start gap-2">
                      <span className="mt-0.5 inline-flex h-4 min-w-[18px] shrink-0 items-center justify-center rounded bg-accent-soft px-1 font-mono text-[10px] font-semibold tabular-nums text-accent-ink">
                        {displayIndex}
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          {hasSafeUrl ? (
                            <a
                              href={citation.source_url!.trim()}
                              target="_blank"
                              rel="noopener noreferrer"
                              title={label}
                              className="inline-flex max-w-full items-center gap-1 font-medium text-accent-ink underline-offset-2 hover:underline"
                            >
                              <span className="min-w-0 truncate">{label}</span>
                              <ExternalLink
                                className="h-3 w-3 shrink-0"
                                strokeWidth={2}
                                aria-hidden="true"
                              />
                            </a>
                          ) : (
                            <span
                              title={label}
                              className="inline-flex max-w-full items-center gap-1 font-medium text-ink"
                            >
                              <FileText
                                className="h-3 w-3 shrink-0 text-ink-mute"
                                strokeWidth={2}
                                aria-hidden="true"
                              />
                              <span className="min-w-0 truncate">{label}</span>
                            </span>
                          )}
                          {!hasSafeUrl && (
                            <span className="rounded-full border border-edgeHair bg-surface-subtle px-1.5 py-0.5 text-[10px] font-medium text-ink-mute">
                              Tài liệu nội bộ
                            </span>
                          )}
                        </div>
                        {citation.section?.trim() && (
                          <p className="mt-0.5 text-[11px] text-ink-mute">
                            {citation.section.trim()}
                          </p>
                        )}
                        {quoteText && (
                          <blockquote className="mt-1.5 border-l-2 border-edgeStrong pl-2.5 text-[11.5px] italic leading-relaxed text-ink-soft">
                            {quoteText}
                          </blockquote>
                        )}
                      </div>
                    </div>
                  </li>
                );
              })}
            </ul>
          </div>
        )}

        {/* Optional internal note input on pending cards */}
        {pending ? (
          <div>
            <label
              htmlFor={noteId}
              className="block text-[11px] font-medium text-ink-soft"
            >
              Ghi chú nội bộ (tuỳ chọn)
            </label>
            <input
              id={noteId}
              type="text"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="Thêm ghi chú nội bộ cho đội CSKH..."
              className="mt-1.5 w-full rounded-lg border border-edgeControl bg-surface px-3 py-2 text-xs text-ink placeholder:text-ink-mute motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 hover:border-ink-soft focus-visible:border-accent bizcare-focus"
            />
          </div>
        ) : (
          r.staff_note?.trim() && (
            <div className="rounded-lg border border-edgeHair bg-surface-subtle/50 px-3.5 py-2.5">
              <p className="text-[10.5px] font-semibold uppercase tracking-wide text-ink-mute">
                Ghi chú nội bộ
              </p>
              <p className="mt-1 whitespace-pre-wrap text-xs leading-relaxed text-ink-soft">
                {r.staff_note}
              </p>
            </div>
          )
        )}
      </div>

      {/* Bottom action bar */}
      {pending && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-edgeHair bg-surface-subtle/40 px-5 py-3">
          <p className="max-w-lg text-[11px] leading-relaxed text-ink-soft">
            Từ chối sẽ không gửi bản nháp; khách nhận thông báo nhân viên sẽ liên hệ trực tiếp.
          </p>
          <div className="flex items-center gap-2">
            <Button
              variant="danger"
              size="sm"
              disabled={isBusy}
              onClick={() => void handleDecide("reject")}
              title="Không gửi bản nháp; khách nhận câu báo nhân viên sẽ liên hệ trực tiếp"
            >
              Từ chối
            </Button>
            <Button
              variant="primary"
              size="sm"
              disabled={isBusy}
              onClick={() => void handleDecide("approve")}
            >
              {isBusy
                ? "Đang gửi..."
                : isDirty
                ? "Gửi bản đã sửa"
                : "Duyệt & gửi"}
            </Button>
          </div>
        </div>
      )}
    </article>
  );
});
