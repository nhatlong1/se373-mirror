"use client";

import React, { useState } from "react";
import { STAFF_UI_TEXT } from "@/config/constants";
import { TicketStatus } from "@/types/staffTicket";
import { cn } from "@/utils";

interface StaffReplyComposerProps {
  currentStatus: TicketStatus;
  isSubmitting: boolean;
  onReply: (message: string, notifyCustomer: boolean) => Promise<boolean>;
}

/** Free-text reply to the customer, embedded in the workspace as one composer. */
export function StaffReplyComposer({
  currentStatus,
  isSubmitting,
  onReply,
}: StaffReplyComposerProps) {
  const [message, setMessage] = useState("");
  const [notifyCustomer, setNotifyCustomer] = useState(true);
  const isClosed = currentStatus === "closed";
  const canSend = message.trim().length > 0 && !isSubmitting;

  const handleSend = async () => {
    if (!canSend) return;
    const succeeded = await onReply(message.trim(), notifyCustomer);
    if (succeeded) {
      setMessage("");
    }
  };

  return (
    <section aria-labelledby="staff-reply-title" className="space-y-2.5 border-t border-edgeHair pt-6">
      <h2 id="staff-reply-title" className="text-[13px] font-semibold text-ink">
        {STAFF_UI_TEXT.REPLY_TITLE}
      </h2>

      {isClosed ? (
        <p className="text-[13px] leading-relaxed text-ink-mute">{STAFF_UI_TEXT.REPLY_CLOSED}</p>
      ) : (
        <div className="rounded-lg border border-edgeControl bg-surface motion-safe:transition-colors motion-safe:duration-150 hover:border-ink-soft focus-within:border-accent">
          <label htmlFor="staff-reply-message" className="sr-only">
            {STAFF_UI_TEXT.REPLY_TITLE}
          </label>
          <textarea
            id="staff-reply-message"
            rows={3}
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            onKeyDown={(event) => {
              if ((event.metaKey || event.ctrlKey) && event.key === "Enter" && canSend) {
                event.preventDefault();
                void handleSend();
              }
            }}
            placeholder={STAFF_UI_TEXT.REPLY_PLACEHOLDER}
            className="w-full resize-y rounded-t-lg border-0 bg-transparent px-3.5 pb-2 pt-3 text-[13.5px] leading-relaxed text-ink placeholder:text-ink-mute bizcare-focus-inset"
          />

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-edgeHair/70 px-3.5 py-2">
            <label
              htmlFor="staff-reply-notify"
              className="flex cursor-pointer select-none items-center gap-2 text-[12px] text-ink-mute"
            >
              <input
                id="staff-reply-notify"
                type="checkbox"
                checked={notifyCustomer}
                onChange={(event) => setNotifyCustomer(event.target.checked)}
                className="h-3.5 w-3.5 cursor-pointer rounded border-edgeStrong accent-accent bizcare-focus"
              />
              {STAFF_UI_TEXT.REPLY_NOTIFY}
            </label>
            <button
              type="button"
              disabled={!canSend}
              onClick={handleSend}
              className={cn(
                "h-8 rounded-md px-3.5 text-[12.5px] font-medium motion-safe:transition-colors motion-safe:duration-150 bizcare-focus",
                canSend
                  ? "cursor-pointer bg-accent text-[color:var(--on-accent)] hover:bg-accent-hover"
                  : "cursor-not-allowed bg-surface-subtle text-ink-mute"
              )}
            >
              {isSubmitting ? STAFF_UI_TEXT.REPLY_SENDING : STAFF_UI_TEXT.REPLY_BUTTON}
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
