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
    <div className="rounded-lg border border-zinc-200 dark:border-zinc-800 p-4 bg-white dark:bg-zinc-900 space-y-3">
      <h4 className="text-xs font-bold uppercase tracking-wider text-zinc-700 dark:text-zinc-300 border-b border-zinc-100 dark:border-zinc-800 pb-2">
        {STAFF_UI_TEXT.REPLY_TITLE}
      </h4>

      {isClosed ? (
        <p className="rounded-md bg-zinc-50 dark:bg-zinc-800/40 border border-zinc-200 dark:border-zinc-700 p-3 text-xs text-zinc-500">
          {STAFF_UI_TEXT.REPLY_CLOSED}
        </p>
      ) : (
        <>
          <textarea
            rows={3}
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            placeholder={STAFF_UI_TEXT.REPLY_PLACEHOLDER}
            className="w-full rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800 px-3 py-2 text-xs text-zinc-900 dark:text-zinc-100 placeholder-zinc-400 focus:outline-none focus:ring-1 focus:ring-blue-500"
          />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label className="flex items-center gap-2 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={notifyCustomer}
                onChange={(event) => setNotifyCustomer(event.target.checked)}
                className="w-3.5 h-3.5 rounded text-blue-600 focus:ring-blue-500 border-zinc-300 dark:border-zinc-600"
              />
              <span className="text-xs text-zinc-600 dark:text-zinc-300">
                {STAFF_UI_TEXT.REPLY_NOTIFY}
              </span>
            </label>
            <button
              type="button"
              disabled={!message.trim() || isSubmitting}
              onClick={handleSend}
              className={`px-4 py-2 rounded-lg text-xs font-semibold transition-all ${
                message.trim() && !isSubmitting
                  ? "bg-blue-600 hover:bg-blue-700 text-white shadow-sm"
                  : "bg-zinc-200 dark:bg-zinc-800 text-zinc-400 cursor-not-allowed"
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
