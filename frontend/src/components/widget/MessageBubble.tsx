"use client";

import React, { useState } from "react";
import { ChevronDown, ChevronUp, ExternalLink, FileText } from "lucide-react";
import { ChatCitation, ChatMessage } from "@/types";
import { formatMessageTime } from "@/utils";

/**
 * LLM hay trả lời bằng markdown nhẹ: hiển thị **đậm**, bỏ dấu `code`, không render HTML.
 */
function renderInline(text: string): React.ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") && part.length > 4 ? (
      <strong key={i}>{part.slice(2, -2)}</strong>
    ) : (
      part.replace(/`([^`]+)`/g, "$1")
    )
  );
}

/**
 * Backend vẫn gắn phần đuôi "\n\nNguồn:\n[1] ..." vào reply để tương thích kênh text thuần
 * (Messenger/eval). Khi widget đã có danh sách `citations` có cấu trúc, bỏ phần đuôi text thuần
 * để tránh lặp lại hai lần.
 */
function stripPlainCitationsFooter(text: string): string {
  return text.replace(/\n\nNguồn:\n(?:\[\d+\][^\n]*(?:\n|$))+$/u, "").trimEnd();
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
    <div className="rounded-xl border border-[#E7E1D5] bg-[#FAF8F3] px-2.5 py-2 text-[11.5px] leading-snug text-[#2B2E28] transition-colors hover:border-[#D9D0BE]">
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 flex-1 items-start gap-1.5">
          <span className="mt-0.5 inline-flex h-4 min-w-[18px] shrink-0 items-center justify-center rounded-md bg-[#EFEAE0] px-1 text-[10px] font-semibold tabular-nums text-[#555046]">
            {displayIndex}
          </span>
          <div className="min-w-0 flex-1">
            {hasUrl ? (
              <a
                href={citation.source_url!.trim()}
                target="_blank"
                rel="noopener noreferrer"
                className="group inline-flex max-w-full items-center gap-1 font-medium text-[#1F5E3B] underline-offset-2 hover:underline"
              >
                <span className="break-words">{label}</span>
                <ExternalLink
                  className="h-3 w-3 shrink-0 opacity-80 transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5"
                  strokeWidth={2}
                  aria-hidden="true"
                />
              </a>
            ) : (
              <span className="inline-flex max-w-full items-center gap-1 font-medium text-[#2B2E28]">
                <FileText
                  className="h-3 w-3 shrink-0 text-[#6F695F]"
                  strokeWidth={2}
                  aria-hidden="true"
                />
                <span className="break-words">{label}</span>
              </span>
            )}
            {citation.section && (
              <div className="mt-0.5 truncate text-[10.5px] text-[#6F695F]" title={citation.section}>
                {citation.section}
              </div>
            )}
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {!hasUrl && (
            <span className="rounded-full border border-[#E2DACB] bg-white px-1.5 py-0.5 text-[9.5px] font-medium text-[#6F695F]">
              Tài liệu nội bộ
            </span>
          )}
          {hasQuote && (
            <button
              type="button"
              onClick={() => setExpanded((prev) => !prev)}
              aria-expanded={expanded}
              className="inline-flex cursor-pointer items-center gap-0.5 rounded-full border border-[#E2DACB] bg-white px-1.5 py-0.5 text-[9.5px] font-medium text-[#4D483F] transition-colors hover:border-[#CBBFA9] hover:bg-[#F3EFE6] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5E3B]/30"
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
      </div>

      {expanded && hasQuote && (
        <blockquote className="mt-2 border-l-2 border-[#C8BCA5] bg-white/80 py-1.5 pl-2.5 pr-2 text-[11px] italic leading-relaxed text-[#4D483F]">
          “{citation.quote!.trim()}”
        </blockquote>
      )}
    </div>
  );
}

interface MessageBubbleProps {
  message: ChatMessage;
}

/**
 * Customer messages use a deep ink bubble; agent messages read like a small
 * written note on white paper. System notices stay as a quiet accent line.
 */
export function MessageBubble({ message }: MessageBubbleProps) {
  const isUser = message.sender === "user";
  const isSystem = message.sender === "system";

  if (isSystem) {
    return (
      <div className="my-1 flex justify-center">
        <span className="max-w-[90%] whitespace-pre-line break-words rounded-full bg-[var(--widget-accent-soft)] px-3 py-1.5 text-center text-[10.5px] font-medium leading-relaxed text-[var(--widget-accent)]">
          {message.text}
        </span>
      </div>
    );
  }

  const time = formatMessageTime(message.timestamp);
  const citations = !isUser && message.citations && message.citations.length > 0 ? message.citations : [];
  const bodyText = citations.length > 0 ? stripPlainCitationsFooter(message.text) : message.text;

  return (
    <div className={`flex flex-col ${isUser ? "items-end" : "items-start"}`}>
      <div
        className={`max-w-[84%] whitespace-pre-line break-words px-3.5 py-2.5 text-[13.5px] leading-[1.55] ${
          isUser
            ? "rounded-[18px] rounded-br-[6px] bg-[#23261F] text-[#FBF9F4] shadow-[0_3px_10px_-4px_rgba(35,38,31,0.35)]"
            : "rounded-[18px] rounded-bl-[6px] border border-[#E7E1D5] bg-white text-[#2B2E28] shadow-[0_1px_2px_rgba(35,38,31,0.04)]"
        }`}
      >
        <div>{isUser ? bodyText : renderInline(bodyText)}</div>

        {citations.length > 0 && (
          <div className="mt-2.5 whitespace-normal border-t border-[#ECE7DC] pt-2">
            <div className="mb-1.5 flex items-center justify-between text-[10.5px] font-semibold uppercase tracking-wide text-[#6F695F]">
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
      {time && (
        <span className="mt-1 px-1 text-[9.5px] font-medium tabular-nums text-[#6F695F] select-none">
          {time}
        </span>
      )}
    </div>
  );
}
