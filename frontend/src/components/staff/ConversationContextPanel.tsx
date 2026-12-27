"use client";

import { ChevronDown, MessageSquare, RotateCw } from "lucide-react";
import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import { Spinner } from "@/components/ui/Spinner";
import { staffConversationService } from "@/services/staffConversationService";
import { ConversationTurn } from "@/types/staffConversation";
import { cn } from "@/utils";

export interface ConversationContextPanelProps {
  workspaceId: string;
  sessionId?: string | null;
  className?: string;
}

function formatTurnTime(iso?: string | null): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" });
}

/**
 * Collapsible, lazy-loaded conversation transcript for a staff review or support ticket.
 * Fetches up to the latest 20 customer and AI turns on first expand.
 */
export const ConversationContextPanel = React.memo(function ConversationContextPanel({
  workspaceId,
  sessionId,
  className,
}: ConversationContextPanelProps) {
  const bodyId = useId();
  const [isExpanded, setIsExpanded] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [turns, setTurns] = useState<ConversationTurn[]>([]);
  const [totalTurns, setTotalTurns] = useState(0);
  const [hasMore, setHasMore] = useState(false);

  const reqSeqRef = useRef(0);
  const cleanSessionId = (sessionId ?? "").trim();
  const targetKey = `${workspaceId}\0${cleanSessionId}`;
  const prevTargetKeyRef = useRef(targetKey);

  // Reset state whenever the target session or workspace changes.
  useEffect(() => {
    if (prevTargetKeyRef.current === targetKey) return;
    prevTargetKeyRef.current = targetKey;
    reqSeqRef.current += 1;
    setIsExpanded(false);
    setIsLoading(false);
    setHasLoaded(false);
    setError(null);
    setTurns([]);
    setTotalTurns(0);
    setHasMore(false);
  }, [targetKey]);

  const fetchTurns = useCallback(async () => {
    if (!cleanSessionId) {
      setHasLoaded(true);
      setTurns([]);
      setTotalTurns(0);
      setHasMore(false);
      return;
    }

    const seq = ++reqSeqRef.current;
    setIsLoading(true);
    setError(null);
    try {
      const data = await staffConversationService.getContext(workspaceId, cleanSessionId, 20);
      if (seq !== reqSeqRef.current) return;
      setTurns(data.turns ?? []);
      setTotalTurns(data.total_turns ?? data.turns?.length ?? 0);
      setHasMore(Boolean(data.has_more));
      setHasLoaded(true);
    } catch (err: unknown) {
      if (seq !== reqSeqRef.current) return;
      setError(err instanceof Error ? err.message : "Không thể tải ngữ cảnh hội thoại");
    } finally {
      if (seq === reqSeqRef.current) setIsLoading(false);
    }
  }, [workspaceId, cleanSessionId]);

  const handleToggle = () => {
    const next = !isExpanded;
    setIsExpanded(next);
    if (next && !hasLoaded && !isLoading) {
      void fetchTurns();
    }
  };

  const countSuffix = hasLoaded
    ? turns.length > 0
      ? hasMore
        ? ` (${turns.length}/${totalTurns} tin nhắn gần nhất)`
        : ` (${turns.length} tin nhắn)`
      : ""
    : "";

  return (
    <div
      className={cn(
        "overflow-hidden rounded-lg border border-edgeHair bg-surface-subtle/50",
        className
      )}
    >
      <button
        type="button"
        aria-expanded={isExpanded}
        aria-controls={bodyId}
        onClick={handleToggle}
        className="flex w-full cursor-pointer items-center justify-between gap-2 px-3.5 py-2.5 text-left text-xs font-medium text-ink motion-safe:transition-colors hover:bg-surface-subtle bizcare-focus-inset"
      >
        <span className="inline-flex min-w-0 items-center gap-2">
          <MessageSquare className="h-3.5 w-3.5 shrink-0 text-ink-soft" strokeWidth={1.8} aria-hidden="true" />
          <span className="truncate">
            Ngữ cảnh hội thoại
            {countSuffix && <span className="font-normal text-ink-soft">{countSuffix}</span>}
          </span>
        </span>
        <ChevronDown
          className={cn(
            "h-4 w-4 shrink-0 text-ink-mute motion-safe:transition-transform motion-safe:duration-150",
            isExpanded && "rotate-180"
          )}
          strokeWidth={1.8}
          aria-hidden="true"
        />
      </button>

      {isExpanded && (
        <div
          id={bodyId}
          className="border-t border-edgeHair/80 px-3.5 py-3"
        >
          {!cleanSessionId ? (
            <p className="text-xs text-ink-mute">
              Không có mã phiên hội thoại liên kết để hiển thị lịch sử.
            </p>
          ) : isLoading ? (
            <div role="status" aria-live="polite" className="flex items-center gap-2 py-2 text-xs text-ink-soft">
              <Spinner size="sm" decorative />
              Đang tải ngữ cảnh hội thoại...
            </div>
          ) : error ? (
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-status-urgent">
              <span role="alert">{error}</span>
              <button
                type="button"
                onClick={() => void fetchTurns()}
                className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-edgeHair bg-surface px-2.5 py-1 text-[11px] font-medium text-ink hover:border-edgeStrong bizcare-focus"
              >
                <RotateCw className="h-3 w-3" aria-hidden="true" />
                Thử lại
              </button>
            </div>
          ) : turns.length === 0 ? (
            <p className="text-xs text-ink-mute">
              Chưa có lịch sử hội thoại cho phiên này.
            </p>
          ) : (
            <div className="flex max-h-72 flex-col gap-2.5 overflow-y-auto pr-1 bizcare-scroll">
              {hasMore && (
                <p className="text-center text-[11px] text-ink-mute">
                  Hiển thị {turns.length} lượt gần nhất trong tổng số {totalTurns} lượt
                </p>
              )}
              {turns.map((turn, index) => {
                const isCustomer = turn.role === "customer";
                const timeLabel = formatTurnTime(turn.timestamp);
                return (
                  <div
                    key={`${turn.role}-${index}`}
                    className={cn(
                      "flex items-start justify-between gap-3",
                      !isCustomer && "flex-row-reverse"
                    )}
                  >
                    <div
                      className={cn(
                        "max-w-[85%] rounded-lg border px-3 py-2",
                        isCustomer
                          ? "border-edgeHair bg-surface"
                          : "border-accent/20 bg-accent-soft/50"
                      )}
                    >
                      <span
                        className={cn(
                          "mb-0.5 block text-[10.5px] font-semibold",
                          isCustomer ? "text-ink-mute" : "text-accent-ink"
                        )}
                      >
                        {isCustomer ? "Khách hàng" : "AI Agent"}
                      </span>
                      <p className="whitespace-pre-wrap text-[12.5px] leading-relaxed text-ink">
                        {turn.content}
                      </p>
                    </div>
                    {timeLabel && (
                      <span className="mt-1 shrink-0 font-mono text-[11px] tabular-nums text-ink-mute">
                        {timeLabel}
                      </span>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
});
