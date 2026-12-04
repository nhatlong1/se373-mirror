"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { StaffAuthGate } from "@/components/staff/StaffAuthGate";
import { STAFF_UI_TEXT } from "@/config/constants";
import { authService } from "@/services/authService";
import { staffReviewService } from "@/services/staffReviewService";
import { User } from "@/types/auth";
import { ReviewDecision, ReviewStatus, StaffReview } from "@/types/staffReview";

const WORKSPACES = [
  { id: "moc-mien-florist", name: "Mộc Miên Florist" },
  { id: "iron-viet-fitness", name: "Iron Việt Fitness" },
];

const STATUS_TABS: { value: ReviewStatus | ""; label: string }[] = [
  { value: "pending", label: "Chờ duyệt" },
  { value: "", label: "Tất cả" },
];

const STATUS_LABEL: Record<ReviewStatus, string> = {
  pending: "Chờ duyệt",
  approved: "Đã duyệt",
  edited: "Đã sửa",
  rejected: "Từ chối",
};

/**
 * Trang nhân viên duyệt câu trả lời của agent trước khi gửi khách (khiếu nại, hoàn tiền,
 * khách bức xúc, câu trả lời có số liệu chưa khớp hệ thống).
 */
export default function StaffReviewsPage() {
  const [user, setUser] = useState<User | null>(null);
  const [isChecking, setIsChecking] = useState(true);

  useEffect(() => {
    const current = authService.getCurrentUser();
    setUser(current && (current.role === "staff" || current.role === "owner") ? current : null);
    setIsChecking(false);
  }, []);

  if (isChecking) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-zinc-50 text-xs text-zinc-500 dark:bg-zinc-950">
        {STAFF_UI_TEXT.SESSION_CHECKING}
      </main>
    );
  }

  if (!user) {
    return <StaffAuthGate onAuthenticated={(authenticated) => setUser(authenticated)} />;
  }

  return <StaffReviewsContent />;
}

function StaffReviewsContent() {
  const [workspace, setWorkspace] = useState(WORKSPACES[0].id);
  const [status, setStatus] = useState<ReviewStatus | "">("pending");
  const [items, setItems] = useState<StaffReview[]>([]);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const list = await staffReviewService.list(workspace, status);
      setItems(list);
      setDrafts((prev) => {
        const next = { ...prev };
        for (const r of list) if (next[r.review_id] === undefined) next[r.review_id] = r.draft_reply;
        return next;
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [workspace, status]);

  useEffect(() => {
    load();
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, [load]);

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
      await staffReviewService.decide(workspace, review.review_id, effective, reply);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <main className="min-h-screen bg-zinc-50 dark:bg-zinc-950 text-zinc-900 dark:text-zinc-100">
      <header className="flex flex-wrap items-center justify-between gap-3 px-6 py-4 bg-white dark:bg-zinc-900 border-b border-zinc-200 dark:border-zinc-800">
        <div>
          <h1 className="text-lg font-semibold">Duyệt câu trả lời của agent</h1>
          <p className="text-xs text-zinc-500">Khách chỉ nhận câu trả lời sau khi nhân viên duyệt, sửa hoặc từ chối.</p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={workspace}
            onChange={(e) => setWorkspace(e.target.value)}
            className="rounded-md border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-800 px-2 py-1.5 text-sm"
          >
            {WORKSPACES.map((ws) => (
              <option key={ws.id} value={ws.id}>
                {ws.name}
              </option>
            ))}
          </select>
          {STATUS_TABS.map((tab) => (
            <button
              key={tab.label}
              onClick={() => setStatus(tab.value)}
              className={`px-3 py-1.5 rounded-md text-sm ${status === tab.value ? "bg-blue-600 text-white" : "bg-zinc-100 dark:bg-zinc-800"}`}
            >
              {tab.label}
            </button>
          ))}
          <Link href="/staff/inbox" className="px-3 py-1.5 rounded-md text-sm bg-zinc-100 dark:bg-zinc-800">
            Ticket →
          </Link>
        </div>
      </header>

      {error && <p className="mx-6 mt-4 rounded-md bg-red-50 text-red-700 px-3 py-2 text-sm">{error}</p>}

      <section className="p-6 grid gap-4 max-w-4xl">
        {items.length === 0 && <p className="text-sm text-zinc-500">Không có yêu cầu nào.</p>}
        {items.map((r) => {
          const pending = r.status === "pending";
          return (
            <article key={r.review_id} className="rounded-lg border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4 grid gap-3">
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <span className="font-mono text-zinc-500">{r.review_id}</span>
                <span className="rounded bg-amber-100 text-amber-800 px-2 py-0.5">{r.reason}</span>
                {r.intent && <span className="rounded bg-zinc-100 dark:bg-zinc-800 px-2 py-0.5">{r.intent}</span>}
                <span className="ml-auto font-medium">{STATUS_LABEL[r.status]}</span>
              </div>
              <div>
                <p className="text-xs font-semibold text-zinc-500 mb-1">Khách nhắn (phiên {r.session_id})</p>
                <p className="text-sm whitespace-pre-wrap">{r.customer_message}</p>
              </div>
              <div>
                <p className="text-xs font-semibold text-zinc-500 mb-1">{pending ? "Bản nháp của agent (sửa được)" : "Đã gửi khách"}</p>
                {pending ? (
                  <textarea
                    value={drafts[r.review_id] ?? r.draft_reply}
                    onChange={(e) => setDrafts((prev) => ({ ...prev, [r.review_id]: e.target.value }))}
                    rows={4}
                    className="w-full rounded-md border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800 p-2 text-sm"
                  />
                ) : (
                  <p className="text-sm whitespace-pre-wrap">{r.final_reply}</p>
                )}
              </div>
              {pending && (
                <div className="flex gap-2">
                  <button
                    disabled={busy === r.review_id}
                    onClick={() => decide(r, "approve")}
                    className="px-3 py-1.5 rounded-md text-sm bg-green-600 text-white disabled:opacity-50"
                  >
                    Duyệt & gửi
                  </button>
                  <button
                    disabled={busy === r.review_id}
                    onClick={() => decide(r, "reject")}
                    className="px-3 py-1.5 rounded-md text-sm bg-zinc-200 dark:bg-zinc-700 disabled:opacity-50"
                    title="Không gửi bản nháp; khách nhận câu báo nhân viên sẽ liên hệ trực tiếp"
                  >
                    Từ chối
                  </button>
                </div>
              )}
            </article>
          );
        })}
      </section>
    </main>
  );
}
