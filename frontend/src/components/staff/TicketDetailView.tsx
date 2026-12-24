"use client";
import { Check, Copy, UserRound } from "lucide-react";

import React, { useState } from "react";
import {
  CHANNEL_LABELS_VI,
  PRIORITY_LABELS_VI,
  STATUS_LABELS_VI,
  StaffTicketDetail,
  StaffTicketDetailResponse,
  TicketPriority,
  TicketStatus,
  formatCategoryLabel,
  HistoryEntry,
} from "@/types/staffTicket";
import { StateActionControls } from "./StateActionControls";
import { StaffReplyComposer } from "./StaffReplyComposer";
import { ConversationContextPanel } from "./ConversationContextPanel";
import { CustomerProfileDrawer } from "@/components/customer/CustomerProfileDrawer";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { SkeletonLine } from "@/components/ui/Skeleton";
import { SrLiveRegion } from "@/components/ui/SrLiveRegion";
import { cn } from "@/utils";
import { workspaceLabel } from "@/config/labels";

interface TicketDetailViewProps {
  detailResponse: StaffTicketDetailResponse | null;
  isLoading: boolean;
  isSubmitting: boolean;
  onTransition: (
    targetStatus: TicketStatus,
    note: string,
    notifyCustomer: boolean
  ) => Promise<boolean>;
  onReply: (message: string, notifyCustomer: boolean) => Promise<boolean>;
}

const STATUS_BADGE_VARIANT: Record<
  TicketStatus,
  "info" | "warning" | "success" | "neutral"
> = {
  open: "info",
  in_progress: "info",
  waiting_customer: "warning",
  resolved: "success",
  closed: "neutral",
};

const CHANNEL_SHORT: Record<string, string> = { widget: "Widget", messenger: "Messenger" };

const PRIORITY_TEXT_COLOR: Record<TicketPriority, string> = {
  urgent: "text-status-urgent",
  high: "text-status-high",
  normal: "text-ink",
  low: "text-ink-soft",
};

const ACTOR_LABELS: Record<HistoryEntry["actor"], string> = {
  agent: "Trợ lý AI",
  staff: "Nhân viên",
  system: "Hệ thống",
  customer: "Khách hàng",
};

function channelLabel(channel?: string | null): string | null {
  if (!channel) return null;
  const text = CHANNEL_LABELS_VI[channel] ?? channel;
  const bare = text.replace(/^Kênh:\s*/i, "");
  return CHANNEL_SHORT[bare.toLowerCase()] ?? bare.charAt(0).toUpperCase() + bare.slice(1);
}

function formatFull(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("vi-VN", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** One plain Vietnamese sentence for a history entry. */
function formatHistorySentence(entry: HistoryEntry): string {
  switch (entry.action) {
    case "created":
      return "đã tạo ticket";
    case "status_changed":
      return `đã chuyển trạng thái: ${
        STATUS_LABELS_VI[entry.from_status as TicketStatus] ?? entry.from_status
      } → ${STATUS_LABELS_VI[entry.to_status as TicketStatus] ?? entry.to_status}`;
    case "replied":
      return "đã phản hồi khách hàng";
    case "customer_notified":
      return "đã thông báo cho khách hàng";
    case "customer_follow_up":
      return "đã nhắn thêm";
    case "note":
      return "đã thêm ghi chú";
    default:
      return entry.action;
  }
}

type TicketNarrativeBlock = {
  label: string;
  text: string;
  followUp: boolean;
};

/** Split the stored detail text into the first description and later customer follow-ups. */
function ticketNarrativeBlocks(details: string): TicketNarrativeBlock[] {
  const text = (details ?? "").replace(/\r\n/g, "\n").trim();
  if (!text) return [];
  return text
    .split(/(?=\[Customer follow-up\])/i)
    .map((raw, index) => {
      const followUp = /^\s*\[Customer follow-up\]/i.test(raw);
      const body = raw.replace(/^\s*\[Customer follow-up\]\s*/i, "").trim();
      if (!body) return null;
      return {
        label: followUp ? "Khách cập nhật" : index === 0 ? "Mô tả ban đầu" : "Ghi chú",
        text: body,
        followUp,
      };
    })
    .filter((block): block is TicketNarrativeBlock => block !== null);
}

function TicketNarrative({ details }: { details: string }) {
  const blocks = ticketNarrativeBlocks(details);
  if (blocks.length === 0) return null;

  return (
    <div className="mt-4 space-y-2.5">
      {blocks.map((block, index) => (
        <article
          key={index}
          className={cn(
            "rounded-xl border px-4 py-3.5",
            block.followUp
              ? "border-accent/15 bg-accent-soft/40"
              : "border-edgeHair bg-surface/70"
          )}
        >
          <div className="mb-1.5 flex items-center gap-2">
            <span
              aria-hidden="true"
              className={cn(
                "h-1.5 w-1.5 rounded-full",
                block.followUp ? "bg-accent" : "bg-edgeStrong"
              )}
            />
            <span className="text-[10.5px] font-semibold uppercase tracking-[0.08em] text-ink-mute">
              {block.label}
            </span>
          </div>
          <p className="whitespace-pre-wrap text-[13.5px] leading-[1.7] text-ink-soft">
            {block.text}
          </p>
        </article>
      ))}
    </div>
  );
}

/** Key-value inspector row: quiet label, right-aligned value, no box. */
function PropertyRow({
  label,
  value,
  mono,
  title,
}: {
  label: string;
  value: React.ReactNode;
  mono?: boolean;
  title?: string;
}) {
  return (
    <div className="flex items-start justify-between gap-3 text-[12.5px] leading-5">
      <dt className="shrink-0 text-ink-mute">{label}</dt>
      <dd
        className={cn(
          "min-w-0 truncate text-right font-medium text-ink",
          mono && "font-mono text-[12px] tabular-nums"
        )}
        title={title ?? (typeof value === "string" ? value : undefined)}
      >
        {value}
      </dd>
    </div>
  );
}

function isUnmaskedPhone(value?: string | null): value is string {
  if (!value) return false;
  const trimmed = value.trim();
  return Boolean(trimmed && trimmed !== "—" && !/x/i.test(trimmed));
}

function isValidCustomerRef(value?: string | null): value is string {
  if (!value) return false;
  const trimmed = value.trim();
  if (!trimmed || trimmed === "—") return false;
  if (/^[\d\s.+()-]*x[\d\s.+()-]*$/i.test(trimmed)) return false;
  return true;
}

export function resolveCustomerProfileId(ticket: StaffTicketDetail): string | null {
  if (isUnmaskedPhone(ticket.customer_phone)) {
    return ticket.customer_phone.trim();
  }
  if (isUnmaskedPhone(ticket.verified_customer_info?.customer_phone)) {
    return ticket.verified_customer_info.customer_phone.trim();
  }
  if (isValidCustomerRef(ticket.customer_ref)) {
    return ticket.customer_ref.trim();
  }
  return null;
}

export function TicketDetailView({
  detailResponse,
  isLoading,
  isSubmitting,
  onTransition,
  onReply,
}: TicketDetailViewProps) {
  const [phoneCopied, setPhoneCopied] = useState(false);
  const [profileDrawerOpen, setProfileDrawerOpen] = useState(false);
  const currentTicketId = detailResponse?.ticket.ticket_id ?? null;
  const [prevTicketId, setPrevTicketId] = useState<string | null>(currentTicketId);

  if (prevTicketId !== currentTicketId) {
    setPrevTicketId(currentTicketId);
    setProfileDrawerOpen(false);
  }

  if (isLoading && !detailResponse) {
    return (
      <div
        className="flex h-full min-h-0 flex-1 flex-col overflow-hidden bg-canvas lg:flex-row"
        aria-busy="true"
      >
        <SrLiveRegion message="Đang tải chi tiết ticket..." />
        <div className="max-w-3xl flex-1 space-y-4 px-8 py-7">
          <SkeletonLine className="h-3 w-40" />
          <SkeletonLine className="h-5 w-3/4" />
          <SkeletonLine className="w-full" />
          <SkeletonLine className="w-11/12" />
          <SkeletonLine className="w-2/3" />
        </div>
        <div className="hidden shrink-0 space-y-3 border-l border-edgeHair bg-surface/50 px-5 py-5 lg:block lg:w-[272px] xl:w-[296px]">
          {[0, 1, 2, 3, 4].map((i) => (
            <SkeletonLine key={i} className={i % 2 === 0 ? "h-3 w-3/4" : "h-3 w-1/2"} />
          ))}
        </div>
      </div>
    );
  }

  if (!detailResponse) {
    return (
      <div className="flex min-h-0 flex-1 items-center justify-center bg-canvas p-6">
        <EmptyState
          title="Chọn một ticket ở danh sách bên trái để xem chi tiết và xử lý."
          hint="Ticket đang chọn sẽ hiển thị thông tin khách hàng và lịch sử vòng đời."
        />
      </div>
    );
  }

  const { ticket } = detailResponse;
  const channel = channelLabel(ticket.channel);
  const categoryLabel = formatCategoryLabel(ticket.category);
  const phone = ticket.customer_phone || ticket.verified_customer_info?.customer_phone || "—";
  const hasCallablePhone = Boolean(phone && phone !== "—" && !/x/i.test(phone));
  const profileCustomerId = resolveCustomerProfileId(ticket);
  const order = ticket.related_order_or_booking || ticket.verified_customer_info?.order_or_booking || null;
  const customerName = ticket.verified_customer_info?.customer_name ?? "—";
  const customerEmail =
    (ticket.verified_customer_info as Record<string, string | undefined> | undefined)?.customer_email ?? null;
  const history = ticket.history ?? [];

  const handleCopyPhone = async () => {
    if (!hasCallablePhone) return;
    try {
      await navigator.clipboard.writeText(phone);
      setPhoneCopied(true);
      setTimeout(() => setPhoneCopied(false), 1600);
    } catch {
      // Clipboard unavailable
    }
  };

  return (
    <div className="relative flex h-full min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-canvas">
      {isLoading && (
        <div
          className="pointer-events-none absolute inset-x-0 top-0 z-10 h-[2px] overflow-hidden bg-accent/15"
          aria-hidden="true"
        >
          <div className="h-full w-1/3 animate-pulse rounded-full bg-accent" />
        </div>
      )}

      <div
        key={ticket.ticket_id}
        className="bizcare-scroll flex min-h-0 flex-1 flex-col overflow-y-auto lg:flex-row lg:overflow-hidden"
        aria-busy={isLoading}
      >
        {/* Center main workspace */}
        <div className="bizcare-scroll min-w-0 flex-none lg:min-h-0 lg:flex-1 lg:overflow-y-auto lg:[scrollbar-gutter:stable]">
          <div className="mx-auto w-full max-w-3xl px-6 py-6 sm:px-8 lg:px-9 lg:py-7">
            {/* Block A — header & customer prose */}
            <div className="overflow-hidden rounded-2xl border border-edgeHair bg-surface shadow-[0_1px_2px_rgba(15,23,42,0.04)]">
              <div className="border-b border-edgeHair bg-gradient-to-br from-accent/[0.045] via-surface to-surface px-5 py-4 sm:px-6">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded-md border border-edgeHair bg-surface/80 px-2 py-0.5 font-mono text-[11px] font-medium tabular-nums text-ink-soft">
                    {ticket.ticket_id}
                  </span>
                  {channel && (
                    <span className="rounded-full border border-edgeHair bg-surface/70 px-2.5 py-0.5 text-[11px] font-medium text-ink-soft">
                      {channel}
                    </span>
                  )}
                  <span className="rounded-full border border-edgeHair bg-surface/70 px-2.5 py-0.5 text-[11px] font-medium text-ink-soft">
                    {categoryLabel}
                  </span>
                  {order && (
                    <span className="rounded-full border border-accent/20 bg-accent-soft/60 px-2.5 py-0.5 text-[11px] font-medium text-accent-ink">
                      Đơn {order}
                    </span>
                  )}
                </div>

                <h1 className="mt-3 max-w-2xl text-[19px] font-semibold leading-[1.45] tracking-[-0.012em] text-ink">
                  {ticket.summary}
                </h1>
              </div>

              <div className="px-5 pb-5 pt-4 sm:px-6">
                <TicketNarrative details={ticket.details} />
                <ConversationContextPanel
                  workspaceId={ticket.workspace_id}
                  sessionId={ticket.conversation_id}
                  className="mt-4"
                />
              </div>
            </div>

            {/* Block B — workflow */}
            <div className="mt-7 space-y-6 border-t border-edgeHair pt-6">
              <StateActionControls
                currentStatus={ticket.status}
                isSubmitting={isSubmitting}
                onTransition={onTransition}
              />
              <StaffReplyComposer
                currentStatus={ticket.status}
                isSubmitting={isSubmitting}
                onReply={onReply}
              />
            </div>

            {/* Block C — activity & history */}
            <div className="mt-7 border-t border-edgeHair pt-6">
              <h2 className="text-[13px] font-semibold text-ink">
                Hoạt động{" "}
                <span className="ml-1 font-normal tabular-nums text-ink-mute">({history.length})</span>
              </h2>
              {history.length === 0 ? (
                <p className="mt-3 text-[12.5px] text-ink-mute">Chưa có hoạt động nào được ghi lại.</p>
              ) : (
                <ol className="mt-4 space-y-4 border-l border-edgeHair pl-5">
                  {history.map((h, idx) => (
                    <li key={idx} className="relative">
                      <span
                        aria-hidden="true"
                        className={cn(
                          "absolute -left-[24.5px] top-[6px] h-2 w-2 rounded-full ring-4 ring-canvas",
                          idx === history.length - 1 ? "bg-accent" : "bg-edgeStrong"
                        )}
                      />
                      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 text-[13px]">
                        <span className="text-ink-soft">
                          <span className="font-medium text-ink">
                            {ACTOR_LABELS[h.actor] ?? h.actor}
                          </span>{" "}
                          {formatHistorySentence(h)}
                        </span>
                        <span className="text-[11.5px] tabular-nums text-ink-mute">
                          {formatFull(h.at)}
                        </span>
                      </div>
                      {h.note && (
                        <p className="mt-1.5 whitespace-pre-wrap rounded-md bg-surface/70 px-3 py-2 text-[13px] leading-relaxed text-ink-soft">
                          {h.note}
                        </p>
                      )}
                    </li>
                  ))}
                </ol>
              )}
            </div>

          </div>
        </div>

        {/* Right properties sidebar */}
        <aside
          aria-label="Thuộc tính ticket"
          className="bizcare-scroll shrink-0 border-t border-edgeHair bg-surface/50 lg:min-h-0 lg:w-[272px] lg:overflow-y-auto lg:border-l lg:border-t-0 xl:w-[296px]"
        >
          <div className="divide-y divide-edgeHair">
            <div className="space-y-3 px-5 py-4">
              <h2 className="text-[12px] font-semibold text-ink">Chi tiết ticket</h2>
              <dl className="space-y-2.5">
                <PropertyRow
                  label="Trạng thái"
                  value={
                    <Badge variant={STATUS_BADGE_VARIANT[ticket.status] ?? "neutral"}>
                      {STATUS_LABELS_VI[ticket.status] ?? ticket.status}
                    </Badge>
                  }
                />
                <PropertyRow
                  label="Mức độ ưu tiên"
                  value={
                    <span className="inline-flex items-center gap-1.5">
                      {(ticket.priority === "urgent" || ticket.priority === "high") && (
                        <span
                          aria-hidden="true"
                          className={cn(
                            "h-1.5 w-1.5 rounded-full",
                            ticket.priority === "urgent" ? "bg-status-urgent" : "bg-status-high"
                          )}
                        />
                      )}
                      <span className={PRIORITY_TEXT_COLOR[ticket.priority] ?? "text-ink"}>
                        {PRIORITY_LABELS_VI[ticket.priority] ?? ticket.priority}
                      </span>
                    </span>
                  }
                />
                {ticket.priority_reason && ticket.priority_reason !== ticket.priority && (
                  <div className="text-[11.5px] leading-relaxed text-ink-mute">
                    <dt className="sr-only">Lý do ưu tiên</dt>
                    <dd>{ticket.priority_reason}</dd>
                  </div>
                )}
                <PropertyRow label="Kênh" value={channel ?? "—"} />
                <PropertyRow label="Danh mục" value={categoryLabel} />
                <PropertyRow label="Doanh nghiệp" value={workspaceLabel(ticket.workspace_id)} />
              </dl>
            </div>

            <div className="space-y-3 px-5 py-4">
              <h2 className="text-[12px] font-semibold text-ink">Khách hàng</h2>
              <dl className="space-y-2.5">
                <PropertyRow
                  label="Số điện thoại"
                  value={
                    <span className="inline-flex items-center gap-1.5">
                      {hasCallablePhone ? (
                        <a
                          href={`tel:${phone}`}
                          className="font-mono text-[12px] tabular-nums text-accent-ink underline-offset-2 hover:underline"
                        >
                          {phone}
                        </a>
                      ) : (
                        <span className="font-mono text-[12px] tabular-nums">{phone}</span>
                      )}
                      {hasCallablePhone && (
                        <>
                          <button
                            type="button"
                            onClick={handleCopyPhone}
                            title={phoneCopied ? "Đã sao chép SĐT" : "Sao chép SĐT"}
                            aria-label={phoneCopied ? "Đã sao chép SĐT" : "Sao chép SĐT"}
                            className="inline-flex h-5 w-5 cursor-pointer items-center justify-center rounded text-ink-mute transition-colors hover:bg-surface-subtle hover:text-ink"
                          >
                            {phoneCopied ? (
                              <Check className="h-3.5 w-3.5 text-status-success" strokeWidth={2.4} aria-hidden="true" />
                            ) : (
                              <Copy className="h-3 w-3" strokeWidth={2} aria-hidden="true" />
                            )}
                          </button>
                          <SrLiveRegion message={phoneCopied ? "Đã sao chép SĐT" : ""} />
                        </>
                      )}
                    </span>
                  }
                />
                <PropertyRow
                  label="Đơn hàng / lịch hẹn"
                  value={order ?? <span className="font-normal text-ink-mute">Không có</span>}
                  mono={Boolean(order)}
                />
                <PropertyRow label="Tên khách hàng" value={customerName} />
                {customerEmail && <PropertyRow label="Email" value={customerEmail} />}
              </dl>
              <div className="pt-1">
                <Button
                  variant="outline"
                  size="sm"
                  className="w-full justify-center"
                  disabled={!profileCustomerId}
                  onClick={() => setProfileDrawerOpen(true)}
                  title={
                    profileCustomerId
                      ? `Xem hồ sơ khách hàng ${profileCustomerId}`
                      : "Chưa có số điện thoại hợp lệ hoặc mã khách hàng để tra cứu hồ sơ"
                  }
                >
                  <UserRound className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
                  Xem hồ sơ khách hàng
                </Button>
              </div>
              <p className="pt-0.5 text-[11px] leading-relaxed text-ink-mute">
                Thông tin liên hệ chỉ hiển thị cho nhân viên đã đăng nhập.
              </p>
            </div>

            <div className="space-y-3 px-5 py-4">
              <h2 className="text-[12px] font-semibold text-ink">Thời gian</h2>
              <dl className="space-y-2.5">
                <PropertyRow
                  label="Tạo lúc"
                  value={
                    <span className="text-[12px] font-normal tabular-nums text-ink-soft">
                      {formatFull(ticket.created_at)}
                    </span>
                  }
                />
                <PropertyRow
                  label="Cập nhật lần cuối"
                  value={
                    <span className="text-[12px] font-normal tabular-nums text-ink-soft">
                      {formatFull(ticket.updated_at)}
                    </span>
                  }
                />
              </dl>
            </div>
          </div>
        </aside>
      </div>

      <CustomerProfileDrawer
        isOpen={profileDrawerOpen}
        workspaceId={ticket.workspace_id}
        customerId={profileCustomerId}
        onClose={() => setProfileDrawerOpen(false)}
      />
    </div>
  );
}
