"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, ChevronUp, Copy, ExternalLink, FileText, RotateCcw, X } from "lucide-react";
import { ChatCitation, ChatMessage } from "@/types";
import { UI_TEXT } from "@/config/constants";
import { MIN_TARGET_SIZE_CLASSES, iconTargetClasses } from "@/components/ui/Button";
import { SrLiveRegion } from "@/components/ui/SrLiveRegion";
import { cn, formatMessageTime } from "@/utils";

const DEFAULT_CONFIRMATION_ACTIONS = ["Đồng ý", "Không đồng ý"];

const TICKET_STATUS_LABELS: Record<string, string> = {
  open: "Mới tiếp nhận",
  in_progress: "Đang xử lý",
  waiting_customer: "Chờ khách phản hồi",
  resolved: "Đã giải quyết",
  closed: "Đã đóng",
};

const REVIEW_STATUS_LABELS: Record<string, string> = {
  approved: "Nhân viên đã duyệt",
  edited: "Nhân viên đã chỉnh sửa",
  rejected: "Phản hồi từ nhân viên",
  pending: "Đang chờ nhân viên duyệt",
};

function formatStatusBadgeLabel(
  value: string | undefined,
  labels: Record<string, string>
): string | null {
  if (typeof value !== "string") return null;
  const normalized = value.trim().toLowerCase();
  if (!normalized) return null;
  if (Object.prototype.hasOwnProperty.call(labels, normalized)) {
    return labels[normalized];
  }
  const readable = normalized.replace(/_/g, " ").trim();
  return readable ? readable.charAt(0).toUpperCase() + readable.slice(1) : null;
}

/**
 * LLM hay trả lời bằng markdown nhẹ: hiển thị **đậm**, bỏ dấu `code`, tuyệt đối không render HTML thô.
 */
function renderInline(text: string): React.ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") && part.length > 4 ? (
      <strong key={i} className="font-semibold text-[var(--w-ink-strong)]">
        {part.slice(2, -2)}
      </strong>
    ) : (
      part.replace(/`([^`]+)`/g, "$1")
    )
  );
}

type FormattedBlock =
  | { type: "paragraph"; lines: string[] }
  | { type: "ul"; items: string[] }
  | { type: "ol"; items: string[] };

const BULLET_LINE_RE = /^\s*(?:[-*•])\s+(.+)$/;
const ORDERED_LINE_RE = /^\s*\d+[.)]\s+(.+)$/;

/**
 * Tách nội dung trợ lý thành các khối paragraph, danh sách bullet (- / *) và danh sách đánh số (1.)
 * hoàn toàn bằng React nodes — không dùng dangerouslySetInnerHTML nên mọi thẻ HTML thô đều bị escape an toàn.
 */
function parseFormattedBlocks(raw: string): FormattedBlock[] {
  const normalized = raw.replace(/\r\n?/g, "\n").trim();
  if (!normalized) return [];

  const blocks: FormattedBlock[] = [];
  const lines = normalized.split("\n");

  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed) {
      // Dòng trống tách đoạn văn hoặc danh sách
      const last = blocks[blocks.length - 1];
      if (last && last.type === "paragraph" && last.lines.length > 0) {
        blocks.push({ type: "paragraph", lines: [] });
      } else if (last && (last.type === "ul" || last.type === "ol")) {
        blocks.push({ type: "paragraph", lines: [] });
      }
      continue;
    }

    const bulletMatch = BULLET_LINE_RE.exec(line);
    if (bulletMatch) {
      const last = blocks[blocks.length - 1];
      if (last && last.type === "ul") {
        last.items.push(bulletMatch[1].trim());
      } else {
        if (last && last.type === "paragraph" && last.lines.length === 0) blocks.pop();
        blocks.push({ type: "ul", items: [bulletMatch[1].trim()] });
      }
      continue;
    }

    const orderedMatch = ORDERED_LINE_RE.exec(line);
    if (orderedMatch) {
      const last = blocks[blocks.length - 1];
      if (last && last.type === "ol") {
        last.items.push(orderedMatch[1].trim());
      } else {
        if (last && last.type === "paragraph" && last.lines.length === 0) blocks.pop();
        blocks.push({ type: "ol", items: [orderedMatch[1].trim()] });
      }
      continue;
    }

    const last = blocks[blocks.length - 1];
    if (last && last.type === "paragraph") {
      last.lines.push(trimmed);
    } else {
      blocks.push({ type: "paragraph", lines: [trimmed] });
    }
  }

  return blocks.filter((b) => (b.type === "paragraph" ? b.lines.length > 0 : b.items.length > 0));
}

function renderFormattedText(text: string): React.ReactNode {
  const blocks = parseFormattedBlocks(text);
  if (blocks.length === 0) return null;

  return (
    <div className="space-y-2 whitespace-normal">
      {blocks.map((block, blockIdx) => {
        if (block.type === "ul") {
          return (
            <ul
              key={blockIdx}
              className="list-disc space-y-1 pl-4 text-[13.5px] leading-[1.55] marker:text-[var(--w-ink-faint)]"
            >
              {block.items.map((item, itemIdx) => (
                <li key={itemIdx} className="pl-0.5">
                  {renderInline(item)}
                </li>
              ))}
            </ul>
          );
        }

        if (block.type === "ol") {
          return (
            <ol
              key={blockIdx}
              className="list-decimal space-y-1 pl-4 text-[13.5px] leading-[1.55] marker:font-medium marker:text-[var(--w-ink-mute)]"
            >
              {block.items.map((item, itemIdx) => (
                <li key={itemIdx} className="pl-0.5">
                  {renderInline(item)}
                </li>
              ))}
            </ol>
          );
        }

        return (
          <p key={blockIdx} className="leading-[1.55]">
            {block.lines.map((line, lineIdx) => (
              <React.Fragment key={lineIdx}>
                {lineIdx > 0 && <br />}
                {renderInline(line)}
              </React.Fragment>
            ))}
          </p>
        );
      })}
    </div>
  );
}

/**
 * Backend vẫn gắn phần đuôi "\n\nNguồn:\n[1] ..." vào reply để tương thích kênh text thuần
 * (Messenger/eval). Khi widget đã có danh sách `citations` có cấu trúc, bỏ phần đuôi text thuần
 * để tránh lặp lại hai lần.
 */
function stripPlainCitationsFooter(text: string): string {
  return text
    .replace(/\n{1,2}Nguồn:\n(?:\[\d+\][^\n]*(?:\n|$))+/gu, "\n\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

function isSafeExternalUrl(url: string | null | undefined): url is string {
  if (!url) return false;
  return /^https?:\/\/\S+$/i.test(url.trim());
}

function CitationCard({ citation }: { citation: ChatCitation }) {
  const [expanded, setExpanded] = useState(false);
  const hasUrl = isSafeExternalUrl(citation.source_url);
  const hasQuote =
    citation.show_quote !== false &&
    Boolean(citation.quote && citation.quote.trim().length > 0);
  const displayIndex = citation.index || 1;
  const label = citation.title || citation.doc_id;

  return (
    <div className="rounded-xl border border-[var(--w-border)] bg-[var(--w-surface-subtle)] px-2.5 py-2 text-[11.5px] leading-snug text-[var(--w-ink-body)] transition-colors hover:border-[var(--w-border-card-hover)]">
      <div className="flex flex-col gap-1.5">
        <div className="flex min-w-0 items-start gap-1.5">
          <span className="mt-0.5 inline-flex h-4 min-w-[18px] shrink-0 items-center justify-center rounded-md bg-[var(--w-badge-bg)] px-1 text-[10px] font-semibold tabular-nums text-[var(--w-ink-badge)]">
            {displayIndex}
          </span>
          <div className="min-w-0 flex-1">
            {hasUrl ? (
              <a
                href={citation.source_url!.trim()}
                target="_blank"
                rel="noopener noreferrer"
                title={label}
                className="group inline-flex max-w-full items-center gap-1 font-medium text-[var(--w-link)] underline-offset-2 hover:underline"
              >
                <span className="min-w-0 truncate">{label}</span>
                <ExternalLink
                  className="h-3 w-3 shrink-0 opacity-80 transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5"
                  strokeWidth={2}
                  aria-hidden="true"
                />
              </a>
            ) : (
              <span
                title={label}
                className="inline-flex max-w-full items-center gap-1 font-medium text-[var(--w-ink-body)]"
              >
                <FileText
                  className="h-3 w-3 shrink-0 text-[var(--w-ink-mute)]"
                  strokeWidth={2}
                  aria-hidden="true"
                />
                <span className="min-w-0 truncate">{label}</span>
              </span>
            )}
            {citation.section && (
              <div className="mt-0.5 truncate text-[10.5px] text-[var(--w-ink-mute)]" title={citation.section}>
                {citation.section}
              </div>
            )}
          </div>
        </div>

        {(!hasUrl || hasQuote) && (
          <div className="flex flex-wrap items-center gap-1.5 pl-6">
            {!hasUrl && (
              <span className="rounded-full border border-[var(--w-border-strong)] bg-[var(--w-surface)] px-1.5 py-0.5 text-[9.5px] font-medium text-[var(--w-ink-mute)]">
                Tài liệu nội bộ
              </span>
            )}
            {hasQuote && (
              <button
                type="button"
                onClick={() => setExpanded((prev) => !prev)}
                aria-expanded={expanded}
                className={cn(
                  "inline-flex cursor-pointer items-center gap-0.5 rounded-full border border-[var(--w-border-strong)] bg-[var(--w-surface)] px-2 py-1 text-[9.5px] font-medium text-[var(--w-ink-mid)] transition-colors hover:border-[var(--w-border-card-hover)] hover:bg-[var(--w-surface-hover)] bizcare-widget-focus/30",
                  MIN_TARGET_SIZE_CLASSES
                )}
              >
                <span>{expanded ? "Ẩn trích dẫn" : "Trích dẫn"}</span>
                {expanded ? (
                  <ChevronUp className="h-2.5 w-2.5" strokeWidth={2.2} aria-hidden="true" />
                ) : (
                  <ChevronDown className="h-2.5 w-2.5" strokeWidth={2.2} aria-hidden="true" />
                )}
              </button>
            )}
          </div>
        )}
      </div>

      {expanded && hasQuote && (
        <blockquote className="mt-2 border-l-2 border-[var(--w-border-quote)] bg-[var(--w-quote-bg)] py-1.5 pl-2.5 pr-2 text-[11px] italic leading-relaxed text-[var(--w-ink-mid)]">
          “{citation.quote!.trim()}”
        </blockquote>
      )}
    </div>
  );
}

interface MessageBubbleProps {
  message: ChatMessage;
  /** Tên trợ lý hiển thị làm nhãn người gửi cho tin nhắn của agent */
  assistantName?: string;
  /** True khi đây là tin nhắn mới nhất của trợ lý (chỉ tin cuối mới hiện nút xác nhận) */
  isLatest?: boolean;
  /** Vô hiệu hóa nút xác nhận khi widget đang gửi request */
  isSubmitting?: boolean;
  /** Callback gửi nội dung xác nhận / từ chối khi khách bấm nút */
  onConfirmAction?: (actionText: string) => void;
  /** Callback gửi lại tin nhắn người dùng khi lượt gửi trước bị lỗi */
  onRetryMessage?: (messageId: string) => void;
}

/**
 * Customer messages use a deep ink bubble; agent messages read like a small
 * written note on white paper. System notices stay as a quiet accent line
 * unless marked as an error variant.
 */
function MessageBubbleComponent({
  message,
  assistantName,
  isLatest = true,
  isSubmitting = false,
  onConfirmAction,
  onRetryMessage,
}: MessageBubbleProps) {
  const [copied, setCopied] = useState(false);
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const isUser = message.sender === "user";
  const isSystem = message.sender === "system";

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    };
  }, []);

  const hasCitations = !isUser && !isSystem && Boolean(message.citations && message.citations.length > 0);
  const time = useMemo(
    () => (isSystem ? "" : formatMessageTime(message.timestamp)),
    [isSystem, message.timestamp]
  );
  const bodyText = useMemo(
    () => (hasCitations ? stripPlainCitationsFooter(message.text) : message.text),
    [hasCitations, message.text]
  );
  const formattedContent = useMemo(
    () => (isUser || isSystem ? null : renderFormattedText(bodyText)),
    [isUser, isSystem, bodyText]
  );

  if (isSystem) {
    const isError = message.variant === "error";
    return (
      <div className="my-1 flex justify-center">
        <span
          role={isError ? "alert" : undefined}
          className={cn(
            "max-w-[90%] whitespace-pre-line break-words rounded-full px-3 py-1.5 text-center text-[10.5px] font-medium leading-relaxed",
            isError
              ? "border border-[var(--w-reject-hover-border)] bg-[var(--w-reject-hover-bg)] text-[var(--w-error-ink)]"
              : "bg-[var(--widget-accent-soft)] text-[var(--w-accent-ink)]"
          )}
        >
          {message.text}
        </span>
      </div>
    );
  }

  const citations = hasCitations && message.citations ? message.citations : [];
  const rawTicketId = !isUser && typeof message.ticket_id === "string" ? message.ticket_id.trim() : "";
  const normalizedTicketId = rawTicketId.replace(/^#+/, "");
  const ticketTag = normalizedTicketId ? `#${normalizedTicketId}` : "";
  const showTicketIdBadge = Boolean(ticketTag) && !bodyText.includes(ticketTag);
  const ticketStatusLabel = !isUser
    ? formatStatusBadgeLabel(message.ticket_status, TICKET_STATUS_LABELS)
    : null;
  const reviewStatusLabel = !isUser
    ? formatStatusBadgeLabel(message.review_status, REVIEW_STATUS_LABELS)
    : null;
  const hasMetadataBadges = showTicketIdBadge || Boolean(ticketStatusLabel) || Boolean(reviewStatusLabel);
  const showConfirmationActions =
    !isUser &&
    Boolean(message.awaiting_confirmation) &&
    isLatest &&
    Boolean(onConfirmAction);
  const confirmationActions =
    message.confirmation_actions && message.confirmation_actions.length > 0
      ? message.confirmation_actions
      : DEFAULT_CONFIRMATION_ACTIONS;

  const handleConfirmClick = (label: string) => {
    if (isSubmitting || !onConfirmAction) return;
    onConfirmAction(label);
  };

  const handleCopy = async () => {
    let ok = false;
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(bodyText);
        ok = true;
      } catch {
        // Cross-origin iframe without clipboard-write permission: fall back to execCommand
      }
    }
    if (!ok) {
      try {
        const ta = document.createElement("textarea");
        ta.value = bodyText;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.top = "-9999px";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        ok = document.execCommand("copy");
        document.body.removeChild(ta);
      } catch {
        ok = false;
      }
    }
    if (ok) {
      setCopied(true);
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
      copyTimerRef.current = setTimeout(() => setCopied(false), 1600);
    }
  };

  return (
    <div className={`group flex flex-col ${isUser ? "items-end" : "items-start"}`}>
      {!isUser && assistantName?.trim() && (
        <span className="mb-1 px-1 text-[10.5px] font-semibold tracking-[-0.01em] text-[var(--w-ink-mute)] select-none">
          {assistantName.trim()}
        </span>
      )}
      <div
        className={cn(
          "max-w-[84%] break-words px-3.5 py-2.5 text-[13.5px] leading-[1.55]",
          isUser
            ? "whitespace-pre-line rounded-[18px] rounded-br-[6px] bg-[var(--w-user-bg)] text-[var(--w-user-ink)] shadow-[0_3px_10px_-4px_rgba(0,0,0,0.35)]"
            : "rounded-[18px] rounded-bl-[6px] border border-[var(--w-border)] bg-[var(--w-surface)] text-[var(--w-ink-body)] shadow-[0_1px_2px_rgba(0,0,0,0.06)]",
          isUser && message.status === "sending" && "opacity-80",
          isUser && message.status === "error" && "ring-1 ring-[var(--w-reject-hover-border)]"
        )}
      >
        {hasMetadataBadges && (
          <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
            {showTicketIdBadge && (
              <span className="inline-flex items-center rounded-full bg-[var(--w-badge-bg)] px-2 py-0.5 text-[10px] font-semibold tracking-tight text-[var(--w-ink-badge)]">
                {ticketTag}
              </span>
            )}
            {ticketStatusLabel && (
              <span className="inline-flex items-center rounded-full border border-[var(--w-border)] bg-[var(--w-surface-subtle)] px-2 py-0.5 text-[10px] font-medium text-[var(--w-ink-mid)]">
                {ticketStatusLabel}
              </span>
            )}
            {reviewStatusLabel && (
              <span className="inline-flex items-center rounded-full bg-[var(--widget-accent-soft)] px-2 py-0.5 text-[10px] font-medium text-[var(--w-accent-ink)]">
                {reviewStatusLabel}
              </span>
            )}
          </div>
        )}
        <div>{isUser ? bodyText : formattedContent}</div>

        {showConfirmationActions && (
          <div
            role="group"
            aria-label="Xác nhận hành động"
            className="mt-2.5 flex flex-wrap items-center gap-2 border-t border-[var(--w-border-divider)] pt-2.5"
          >
            {confirmationActions.map((label, idx) => {
              const isReject = label.toLowerCase().includes("không");
              return (
                <button
                  key={`${label}-${idx}`}
                  type="button"
                  disabled={isSubmitting}
                  onClick={() => handleConfirmClick(label)}
                  className={
                    isReject
                      ? "inline-flex cursor-pointer items-center gap-1 rounded-full border border-[var(--w-border-input)] bg-[var(--w-surface)] px-3 py-1.5 text-[12px] font-semibold text-[var(--w-ink-mid)] transition-colors hover:border-[var(--w-reject-hover-border)] hover:bg-[var(--w-reject-hover-bg)] hover:text-[var(--w-reject-hover-ink)] bizcare-widget-focus disabled:cursor-not-allowed disabled:opacity-50"
                      : "inline-flex cursor-pointer items-center gap-1 rounded-full bg-[var(--widget-accent)] px-3.5 py-1.5 text-[12px] font-semibold text-white shadow-xs transition-opacity hover:opacity-90 bizcare-widget-focus disabled:cursor-not-allowed disabled:opacity-50"
                  }
                >
                  {isReject ? (
                    <X className="h-3.5 w-3.5" strokeWidth={2.2} aria-hidden="true" />
                  ) : (
                    <Check className="h-3.5 w-3.5" strokeWidth={2.4} aria-hidden="true" />
                  )}
                  <span>{label}</span>
                </button>
              );
            })}
          </div>
        )}

        {citations.length > 0 && (
          <div className="mt-2.5 whitespace-normal border-t border-[var(--w-border-divider)] pt-2">
            <div className="mb-1.5 flex items-center justify-between text-[10.5px] font-semibold uppercase tracking-wide text-[var(--w-ink-mute)]">
              <span>Nguồn tham khảo ({citations.length})</span>
            </div>
            <div className="space-y-1.5">
              {citations.map((citation, idx) => (
                <CitationCard
                  key={`${citation.doc_id}-${citation.index}-${idx}`}
                  citation={citation}
                />
              ))}
            </div>
          </div>
        )}
      </div>
      <div
        className={`mt-1 flex items-center gap-1.5 px-1 ${
          isUser ? "flex-row-reverse" : "flex-row"
        }`}
      >
        {time && (
          <span className="text-[9.5px] font-medium tabular-nums text-[var(--w-ink-mute)] select-none">
            {time}
          </span>
        )}
        {isUser && message.status === "error" && onRetryMessage && (
          <button
            type="button"
            onClick={() => onRetryMessage(message.id)}
            aria-label={UI_TEXT.RETRY_MESSAGE_LABEL}
            title={UI_TEXT.RETRY_MESSAGE_LABEL}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1 rounded-full border border-[var(--w-reject-hover-border)] bg-[var(--w-reject-hover-bg)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--w-error-ink)] motion-safe:transition-opacity hover:opacity-85 bizcare-widget-focus",
              MIN_TARGET_SIZE_CLASSES
            )}
          >
            <RotateCcw className="h-3 w-3" strokeWidth={2.2} aria-hidden="true" />
            <span>{UI_TEXT.RETRY}</span>
          </button>
        )}
        {bodyText.trim().length > 0 && (
          <>
            <button
              type="button"
              onClick={handleCopy}
              title={copied ? "Đã sao chép" : "Sao chép tin nhắn"}
              aria-label={copied ? "Đã sao chép tin nhắn" : "Sao chép tin nhắn"}
              className={iconTargetClasses(
                cn(
                  "h-6 w-6 cursor-pointer rounded-md text-[var(--w-ink-mute)] motion-safe:transition-all hover:bg-[var(--w-surface-subtle)] hover:text-[var(--w-ink-strong)] focus-visible:opacity-100 bizcare-widget-focus/40",
                  copied ? "opacity-100 text-emerald-500" : "opacity-0 group-hover:opacity-100"
                )
              )}
            >
              {copied ? (
                <Check className="h-3 w-3" strokeWidth={2.4} aria-hidden="true" />
              ) : (
                <Copy className="h-3 w-3" strokeWidth={2} aria-hidden="true" />
              )}
            </button>
            <SrLiveRegion message={copied ? "Đã sao chép tin nhắn" : ""} />
          </>
        )}
      </div>
    </div>
  );
}

export const MessageBubble = React.memo(MessageBubbleComponent);
MessageBubble.displayName = "MessageBubble";
