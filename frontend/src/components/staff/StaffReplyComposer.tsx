"use client";

import React, { useState } from "react";
import { Button } from "@/components/ui/Button";
import { STAFF_UI_TEXT } from "@/config/constants";
import { TicketStatus } from "@/types/staffTicket";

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
            <Button
              variant="primary"
              size="sm"
              disabled={!canSend}
              onClick={handleSend}
            >
              {isSubmitting ? STAFF_UI_TEXT.REPLY_SENDING : STAFF_UI_TEXT.REPLY_BUTTON}
            </Button>
          </div>
        </div>
      )}
    </section>
  );
}
