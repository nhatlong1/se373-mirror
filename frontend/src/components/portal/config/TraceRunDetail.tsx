"use client";

import React, { useState } from "react";
import { TraceRunDetail as Detail, TraceToolCall } from "@/types/portalConfig";
import { StatusPill, formatDateTime, formatNumber, formatUsd } from "./shared";

const NODE_LABELS: Record<string, string> = {
  load_context: "Nạp ngữ cảnh hội thoại (UC-06)",
  classify: "Phân loại ý định (UC-01)",
  uc01_reply: "Trả lời trực tiếp (UC-01)",
  uc02: "Trả lời FAQ có trích dẫn (UC-02)",
  uc03: "Agent tra cứu / ticket (UC-03, UC-04)",
  uc08_review: "Reviewer kiểm tra bản nháp (UC-08)",
  check_review: "Kiểm tra cần nhân viên duyệt",
  open_review: "Mở yêu cầu duyệt",
  await_review: "Chờ nhân viên duyệt (interrupt)",
  deliver: "Gửi câu trả lời",
};

// P3-T12: result of the send_message tool call on Messenger
const DELIVERY_LABEL: Record<string, string> = {
  sent: "đã gửi",
  blocked: "bị chặn (ngoài 24 giờ)",
  failed: "lỗi",
};

export function JsonBlock({ value, max = 600 }: { value: unknown; max?: number }) {
  const [full, setFull] = useState(false);
  const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  const long = (text ?? "").length > max;
  return (
    <div>
      <pre className="text-[11px] font-mono bg-zinc-50 dark:bg-zinc-950 border border-zinc-200 dark:border-zinc-800 rounded-lg p-2 overflow-x-auto whitespace-pre-wrap break-all">
        {long && !full ? `${text.slice(0, max)}…` : text}
      </pre>
      {long && (
        <button className="text-[11px] text-blue-600 hover:underline mt-1" onClick={() => setFull(!full)}>
          {full ? "Thu gọn" : "Xem đầy đủ"}
        </button>
      )}
    </div>
  );
}

function Section({ title, badge, children }: { title: string; badge?: string; children: React.ReactNode }) {
  return (
    <section className="border-t border-zinc-200 dark:border-zinc-800 pt-4">
      <h4 className="text-xs font-bold uppercase tracking-wide text-zinc-600 dark:text-zinc-400 mb-2 flex items-center gap-2">
        {title}
        {badge && <span className="normal-case font-mono text-[10px] px-1.5 py-0.5 rounded bg-blue-500/10 text-blue-700 dark:text-blue-300">{badge}</span>}
      </h4>
      {children}
    </section>
  );
}

function ToolCallCard({ call }: { call: TraceToolCall }) {
  const [open, setOpen] = useState(false);
  const failed = call.status === "error";
  return (
    <div className="rounded-lg border border-zinc-200 dark:border-zinc-800">
      <button onClick={() => setOpen(!open)} className="w-full flex items-center gap-2 px-3 py-2 text-left text-xs" aria-expanded={open}>
        <span className="text-zinc-400">{open ? "▾" : "▸"}</span>
        <span className="font-mono font-semibold">{call.tool_name}</span>
        <StatusPill state={failed ? "fail" : "ok"} label={failed ? "lỗi" : (call.status ?? "ok")} />
        <span className="ml-auto text-zinc-500 tabular-nums">{call.latency_ms !== undefined ? `${call.latency_ms} ms` : ""}</span>
      </button>
      {open && (
        <div className="px-3 pb-3 grid md:grid-cols-2 gap-2">
          <div>
            <div className="text-[10px] font-semibold text-zinc-500 mb-1">Tham số</div>
            <JsonBlock value={call.arguments} />
          </div>
          <div>
            <div className="text-[10px] font-semibold text-zinc-500 mb-1">Kết quả</div>
            <JsonBlock value={call.error ?? call.output} />
          </div>
        </div>
      )}
    </div>
  );
}

type Round = {
  round_index?: number;
  draft?: string;
  revised_draft?: string | null;
  reviewer_latency_ms?: number;
  review?: { verdict?: string; findings?: { rule?: string; severity?: string; span?: string; message?: string; suggestion?: string }[] };
};

export function TraceRunDetail({ detail }: { detail: Detail }) {
  const s = detail.summary;
  const [showRaw, setShowRaw] = useState(false);
  const maxNode = Math.max(1, ...detail.nodes.map((n) => n.latency_ms ?? 0));
  const rounds = (detail.reviewer?.rounds ?? []) as Round[];
  const retrieval = detail.retrieval;

  return (
    <div className="space-y-4 text-sm">
      <header className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <code className="text-xs font-bold">{s.run_id}</code>
          <StatusPill
            state={s.status === "success" ? "ok" : s.status === "error" ? "fail" : "warn"}
            label={s.status === "success" ? "Thành công" : s.status === "error" ? "Lỗi" : "Chờ nhân viên duyệt"}
          />
          {s.use_cases.map((uc) => (
            <span key={uc} className="text-[10px] font-mono font-bold px-1.5 py-0.5 rounded bg-blue-500/10 text-blue-700 dark:text-blue-300">
              {uc}
            </span>
          ))}
        </div>
        <div className="text-xs text-zinc-500 flex flex-wrap gap-x-4 gap-y-1">
          <span>
            Hội thoại: <code>{s.conversation_id}</code> ({s.channel}
            {s.delivery ? `, gửi qua Messenger: ${DELIVERY_LABEL[s.delivery] ?? s.delivery}` : ""})
          </span>
          <span>{formatDateTime(s.timestamp)}</span>
          <span>Độ trễ: {s.latency_ms !== null ? `${formatNumber(Math.round(s.latency_ms))} ms` : "—"}</span>
          <span>Token: {formatNumber(detail.tokens.total_tokens)}</span>
          <span>Chi phí ước tính: {formatUsd(detail.tokens.estimated_cost_usd)}</span>
        </div>
      </header>

      <Section title="Tin nhắn & câu trả lời" badge="đã che PII">
        <div className="space-y-2">
          <div className="rounded-lg bg-zinc-100 dark:bg-zinc-800 px-3 py-2 text-xs"><b>Khách:</b> {detail.input_message || "—"}</div>
          <div className="rounded-lg bg-blue-50 dark:bg-blue-950/40 px-3 py-2 text-xs"><b>Trợ lý:</b> {detail.final_response || "—"}</div>
        </div>
      </Section>

      <Section title="Các node đã chạy" badge={`${detail.nodes.length}`}>
        {detail.nodes.length === 0 ? (
          <div className="text-xs text-zinc-500">Trace cũ (trước P3-T11) chưa ghi danh sách node của workflow.</div>
        ) : (
          <ol className="space-y-1">
            {detail.nodes.map((n, i) => (
              <li key={i} className="grid grid-cols-[1.5rem_minmax(0,1fr)_8rem_4.5rem] items-center gap-2 text-xs">
                <span className="text-zinc-400 tabular-nums">{i + 1}.</span>
                <span className="truncate">
                  {n.scope === "uc03" && <span className="text-zinc-400">UC-03 › </span>}
                  {n.scope === "staff_review" && <span className="text-zinc-400">Sau duyệt › </span>}
                  {NODE_LABELS[n.node] ?? n.node} <code className="text-[10px] text-zinc-400">{n.node}</code>
                  {n.status && n.status !== "success" && (
                    <span className="ml-1"><StatusPill state={n.status === "error" ? "fail" : "warn"} label={n.status} /></span>
                  )}
                </span>
                <span className="h-2 rounded-full bg-zinc-100 dark:bg-zinc-800 overflow-hidden">
                  <span className="block h-full bg-blue-600 dark:bg-blue-500 rounded-full" style={{ width: `${((n.latency_ms ?? 0) / maxNode) * 100}%` }} />
                </span>
                <span className="text-right tabular-nums text-zinc-500">{n.latency_ms !== undefined ? `${n.latency_ms} ms` : ""}</span>
              </li>
            ))}
          </ol>
        )}
      </Section>

      <Section title="Phân loại ý định" badge="UC-01">
        {detail.classification ? <JsonBlock value={detail.classification} /> : <div className="text-xs text-zinc-500">Không có (lượt đang chờ xác nhận ghi bỏ qua bước phân loại).</div>}
      </Section>

      {retrieval && (
        <Section title="Đoạn truy xuất" badge="UC-02">
          {retrieval.no_info && <div className="text-xs mb-2"><StatusPill state="warn" label="Không có thông tin trong kho" /> {retrieval.reason}</div>}
          <table className="w-full text-xs">
            <thead className="text-zinc-500 text-left">
              <tr>
                <th className="py-1 font-semibold">doc_id</th>
                <th className="py-1 font-semibold">Phiên bản</th>
                <th className="py-1 font-semibold">Mục</th>
                <th className="py-1 font-semibold text-right">Điểm</th>
              </tr>
            </thead>
            <tbody>
              {(retrieval.documents ?? []).map((d, i) => (
                <tr key={i} className="border-t border-zinc-100 dark:border-zinc-800">
                  <td className="py-1 font-mono break-all">{d.doc_id}</td>
                  <td className="py-1">{d.version ? `v${d.version}` : "—"}</td>
                  <td className="py-1">{d.section || d.title}</td>
                  <td className="py-1 text-right tabular-nums">{d.score ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {(retrieval.citations ?? []).length > 0 && (
            <ul className="mt-2 space-y-1 text-xs">
              {(retrieval.citations ?? []).map((c, i) => (
                <li key={i}>
                  <b>[{i + 1}]</b> {c.title} · {c.section} {c.quote && <q className="text-zinc-500">{c.quote}</q>}
                </li>
              ))}
            </ul>
          )}
        </Section>
      )}

      {detail.tool_calls.length > 0 && (
        <Section title="Tool call" badge={`${detail.tool_calls.length}`}>
          <div className="space-y-2">
            {detail.tool_calls.map((c, i) => (
              <ToolCallCard key={i} call={c} />
            ))}
          </div>
        </Section>
      )}

      <Section title="Skill đã gọi">
        {detail.skills.length === 0 ? (
          <div className="text-xs text-zinc-500">Không ghi nhận.</div>
        ) : (
          <div className="flex flex-wrap gap-2">
            {detail.skills.map((sk, i) => (
              <span key={i} className="text-xs px-2 py-1 rounded-lg border border-zinc-200 dark:border-zinc-700">
                <code className="font-semibold">{sk.skill}</code> <span className="text-zinc-400">← {sk.node}</span>
              </span>
            ))}
          </div>
        )}
      </Section>

      <Section title="Review" badge="UC-08 + nhân viên">
        <div className="space-y-2 text-xs">
          <div className="flex flex-wrap gap-4">
            <span>Reviewer: {detail.review.uc08_verdict ? <b>{detail.review.uc08_verdict}</b> : "—"}</span>
            <span>Nhân viên duyệt: {detail.review.staff_status ? <b>{detail.review.staff_status}</b> : "không cần"}</span>
            {detail.review.staff_reason && <span>Lý do: {detail.review.staff_reason}</span>}
          </div>
          {rounds.map((r, i) => (
            <div key={i} className="rounded-lg border border-zinc-200 dark:border-zinc-800 p-2 space-y-1">
              <div className="font-semibold">
                Vòng {r.round_index ?? i}: {r.review?.verdict ?? "—"}{" "}
                <span className="text-zinc-400 font-normal">{r.reviewer_latency_ms ? `${Math.round(r.reviewer_latency_ms)} ms` : ""}</span>
              </div>
              {r.draft && <div className="text-zinc-500">Bản nháp: {r.draft}</div>}
              {(r.review?.findings ?? []).map((f, j) => (
                <div key={j} className="pl-2 border-l-2 border-amber-400">
                  <b>{f.rule}</b> ({f.severity}): {f.message} {f.span && <q className="text-zinc-500">{f.span}</q>}
                </div>
              ))}
              {r.revised_draft && <div>Viết lại: {r.revised_draft}</div>}
            </div>
          ))}
        </div>
      </Section>

      <Section title="Token & chi phí ước tính">
        <table className="w-full text-xs">
          <thead className="text-zinc-500 text-left">
            <tr>
              <th className="py-1 font-semibold">Nguồn</th>
              <th className="py-1 font-semibold text-right">Prompt</th>
              <th className="py-1 font-semibold text-right">Completion</th>
              <th className="py-1 font-semibold text-right">Tổng</th>
              <th className="py-1 font-semibold text-right">Chi phí</th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {detail.tokens.sources.map((src, i) => (
              <tr key={i} className="border-t border-zinc-100 dark:border-zinc-800">
                <td className="py-1">
                  {src.source}
                  {src.llm_calls ? <span className="text-zinc-400"> · {src.llm_calls} lần gọi LLM</span> : null}
                </td>
                <td className="py-1 text-right">{formatNumber(src.prompt_tokens)}</td>
                <td className="py-1 text-right">{formatNumber(src.completion_tokens)}</td>
                <td className="py-1 text-right">{formatNumber(src.total_tokens)}</td>
                <td className="py-1 text-right">{formatUsd(src.estimated_cost_usd)}</td>
              </tr>
            ))}
            <tr className="border-t border-zinc-300 dark:border-zinc-700 font-semibold">
              <td className="py-1">Cả lượt</td>
              <td className="py-1 text-right">{formatNumber(detail.tokens.prompt_tokens)}</td>
              <td className="py-1 text-right">{formatNumber(detail.tokens.completion_tokens)}</td>
              <td className="py-1 text-right">{formatNumber(detail.tokens.total_tokens)}</td>
              <td className="py-1 text-right">{formatUsd(detail.tokens.estimated_cost_usd)}</td>
            </tr>
          </tbody>
        </table>
      </Section>

      {(detail.memory || detail.compaction || detail.ticket_branch.length > 0 || detail.money_guard || detail.confirmations.length > 0) && (
        <Section title="Bộ nhớ, ticket, xác nhận">
          <div className="grid md:grid-cols-2 gap-2">
            {detail.memory && (
              <div className="text-xs">
                <b>UC-06 bộ nhớ:</b> nạp {detail.memory.history_turns ?? 0} tin nhắn trước của hội thoại
              </div>
            )}
            {detail.compaction && <div><div className="text-[10px] font-semibold text-zinc-500">UC-06 nén context</div><JsonBlock value={detail.compaction} /></div>}
            {detail.ticket_branch.length > 0 && <div><div className="text-[10px] font-semibold text-zinc-500">UC-04 ticket</div><JsonBlock value={detail.ticket_branch} /></div>}
            {detail.money_guard && <div><div className="text-[10px] font-semibold text-zinc-500">Chặn hứa tiền</div><JsonBlock value={detail.money_guard} /></div>}
            {detail.confirmations.length > 0 && <div><div className="text-[10px] font-semibold text-zinc-500">Xác nhận ghi</div><JsonBlock value={detail.confirmations} /></div>}
          </div>
        </Section>
      )}

      {detail.errors.length > 0 && (
        <Section title="Lỗi">
          {detail.errors.map((e, i) => (
            <div key={i} className="text-xs text-red-600 dark:text-red-400 font-mono">{e}</div>
          ))}
        </Section>
      )}

      <Section title="Trace gốc (JSONL)">
        <button className="text-xs text-blue-600 hover:underline" onClick={() => setShowRaw(!showRaw)}>
          {showRaw ? "Ẩn" : `Xem ${detail.raw.length} dòng trace gốc`}
        </button>
        {showRaw && <div className="mt-2"><JsonBlock value={detail.raw} max={200000} /></div>}
      </Section>
    </div>
  );
}
