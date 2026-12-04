"use client";

import React, { useState } from "react";
import { STAFF_UI_TEXT } from "@/config/constants";
import { TicketStatus } from "@/types/staffTicket";

interface StaffReplyComposerProps {
  currentStatus: TicketStatus;
  isSubmitting: boolean;
  onReply: (message: string, notifyCustomer: boolean) => Promise<void>;
}

/** Free-text reply to the customer (P3-T14 I4), separate from a status transition. */
export function StaffReplyComposer({
  currentStatus,
  isSubmitting,
  onReply,
}: StaffReplyComposerProps) {
  const [message, setMessage] = useState("");
  const [notifyCustomer, setNotifyCustomer] = useState(true);
  const isClosed = currentStatus === "closed";

  const handleSend = async () => {
    if (!message.trim()) return;
    await onReply(message.trim(), notifyCustomer);
    setMessage("");
  };

  return (
    <div className="space-y-3 rounded-2xl border border-slate-900/[0.08] bg-white/80 p-4 shadow-glass backdrop-blur-md dark:border-white/[0.08] dark:bg-ink-900/85">
      <h4 className="border-b border-slate-900/[0.06] pb-2 text-xs font-bold uppercase tracking-wider text-slate-700 dark:border-white/[0.06] dark:text-slate-300">
        {STAFF_UI_TEXT.REPLY_TITLE}
      </h4>

      {isClosed ? (
        <p className="rounded-xl border border-slate-900/[0.06] bg-slate-900/[0.03] p-3 text-xs text-slate-600 dark:border-white/[0.06] dark:bg-white/[0.04] dark:text-slate-400">
          {STAFF_UI_TEXT.REPLY_CLOSED}
        </p>
      ) : (
        <>
          <div className="space-y-1">
            <label
              htmlFor="staff-reply-message"
              className="block text-xs font-medium text-slate-700 dark:text-slate-300"
            >
              {STAFF_UI_TEXT.REPLY_TITLE}
            </label>
            <textarea
              id="staff-reply-message"
              rows={3}
              value={message}
              onChange={(event) => setMessage(event.target.value)}
              placeholder={STAFF_UI_TEXT.REPLY_PLACEHOLDER}
              className="w-full rounded-xl border border-slate-200 bg-white/90 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:border-white/10 dark:bg-ink-850/90 dark:text-slate-100"
            />
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <input
                id="staff-reply-notify"
                type="checkbox"
                checked={notifyCustomer}
                onChange={(event) => setNotifyCustomer(event.target.checked)}
                className="h-3.5 w-3.5 cursor-pointer rounded border-slate-300 text-indigo-600 focus:ring-indigo-500 dark:border-slate-600"
              />
              <label
                htmlFor="staff-reply-notify"
                className="cursor-pointer select-none text-xs text-slate-600 dark:text-slate-300"
              >
                {STAFF_UI_TEXT.REPLY_NOTIFY}
              </label>
            </div>
            <button
              type="button"
              disabled={!message.trim() || isSubmitting}
              onClick={handleSend}
              className={`cursor-pointer rounded-xl px-4 py-2 text-xs font-semibold motion-safe:transition-[box-shadow,opacity,background-color] motion-safe:duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 ${
                message.trim() && !isSubmitting
                  ? "bg-gradient-to-r from-indigo-500 to-violet-500 text-white hover:shadow-glow"
                  : "cursor-not-allowed bg-slate-900/5 text-slate-500 dark:bg-white/10 dark:text-slate-400"
              }`}
            >
              {isSubmitting ? STAFF_UI_TEXT.REPLY_SENDING : STAFF_UI_TEXT.REPLY_BUTTON}
            </button>
          </div>
        </>
      )}
    </div>
  );
}
