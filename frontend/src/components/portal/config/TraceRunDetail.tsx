"use client";

import React, { useState } from "react";
import { TraceRunDetail as Detail, TraceToolCall } from "@/types/portalConfig";
import { StatusPill, formatDateTime, formatNumber, formatUsd } from "./shared";
import {
  REVIEW_RULE_LABELS,
  REVIEW_STATUS_LABELS,
  REVIEW_VERDICT_LABELS,
  SEVERITY_LABELS,
  skillLabel,
  toolLabel,
  useCaseLabel,
} from "@/config/labels";

const NODE_LABELS: Record<string, string> = {
  load_context: "Nạp ngữ cảnh hội thoại",
  classify: "Phân loại ý định",
  uc01_reply: "Trả lời trực tiếp",
  uc02: "Trả lời câu hỏi thường gặp có trích dẫn",
  uc03: "Tra cứu & tạo ticket",
  uc08_review: "Kiểm tra bản nháp",
  check_review: "Kiểm tra cần nhân viên duyệt",
  open_review: "Mở yêu cầu duyệt",
  await_review: "Chờ nhân viên duyệt",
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
      <pre className="text-[11px] font-mono bg-surface-subtle border border-edgeHair rounded-lg p-2 overflow-x-auto whitespace-pre-wrap break-all text-ink-soft">
        {long && !full ? `${text.slice(0, max)}…` : text}
      </pre>
      {long && (
        <button
          className="mt-1 cursor-pointer rounded text-[11px] font-medium text-accent-ink hover:text-accent-hover hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40"
          onClick={() => setFull(!full)}
        >
          {full ? "Thu gọn" : "Xem đầy đủ"}
        </button>
      )}
    </div>
  );
}

function Section({ title, badge, children }: { title: string; badge?: string; children: React.ReactNode }) {
  return (
    <section className="border-t border-edgeHair pt-4">
      <h4 className="text-xs font-semibold text-ink-soft mb-2 flex items-center gap-2">
        {title}
        {badge && <span className="font-mono text-[10px] font-normal px-1.5 py-0.5 rounded border border-edgeHair bg-surface-subtle text-ink-mute">{badge}</span>}
      </h4>
      {children}
    </section>
  );
}

function ToolCallCard({ call }: { call: TraceToolCall }) {
  const [open, setOpen] = useState(false);
  const failed = call.status === "error";
  return (
    <div className="rounded-lg border border-edgeHair">
      <button onClick={() => setOpen(!open)} className="w-full flex items-center gap-2 px-3 py-2 text-left text-xs motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40" aria-expanded={open}>
        <span className="text-ink-mute">{open ? "▾" : "▸"}</span>
        <span className="font-semibold text-ink" title={call.tool_name}>{toolLabel(call.tool_name)}</span>
        <StatusPill state={failed ? "fail" : "ok"} label={failed ? "lỗi" : (call.status ?? "ok")} />
        <span className="ml-auto text-ink-mute tabular-nums">{call.latency_ms !== undefined ? `${call.latency_ms} ms` : ""}</span>
      </button>
      {open && (
        <div className="px-3 pb-3 grid md:grid-cols-2 gap-2">
          <div>
            <div className="text-[10px] font-semibold text-ink-mute mb-1">Tham số</div>
            <JsonBlock value={call.arguments} />
          </div>
          <div>
            <div className="text-[10px] font-semibold text-ink-mute mb-1">Kết quả</div>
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
          <span className="text-xs font-semibold text-ink" title={s.run_id}>Lượt xử lý</span>
          <StatusPill
            state={s.status === "success" ? "ok" : s.status === "error" ? "fail" : "warn"}
            label={s.status === "success" ? "Thành công" : s.status === "error" ? "Lỗi" : "Chờ nhân viên duyệt"}
          />
          {s.use_cases.map((uc) => (
            <span key={uc} className="text-[10px] font-semibold px-1.5 py-0.5 rounded border border-edgeHair bg-surface-subtle text-ink-soft">
              {useCaseLabel(uc)}
            </span>
          ))}
        </div>
        <div className="text-xs text-ink-mute flex flex-wrap gap-x-4 gap-y-1">
          <span title={s.conversation_id}>
            Hội thoại ({s.channel}
            {s.delivery ? `, gửi qua Messenger: ${DELIVERY_LABEL[s.delivery] ?? "đã xử lý"}` : ""})
          </span>
          <span>{formatDateTime(s.timestamp)}</span>
          <span>Độ trễ: {s.latency_ms !== null ? `${formatNumber(Math.round(s.latency_ms))} ms` : "—"}</span>
          <span>Lượng xử lý: {formatNumber(detail.tokens.total_tokens)}</span>
          <span>Chi phí ước tính: {formatUsd(detail.tokens.estimated_cost_usd)}</span>
        </div>
      </header>

      <Section title="Tin nhắn & câu trả lời" badge="đã ẩn thông tin cá nhân">
        <div className="space-y-2">
          <div className="rounded-lg bg-surface-subtle px-3 py-2 text-xs text-ink"><b>Khách:</b> {detail.input_message || "—"}</div>
          <div className="rounded-lg bg-accent-soft px-3 py-2 text-xs text-ink border border-accent/15"><b>Trợ lý:</b> {detail.final_response || "—"}</div>
        </div>
      </Section>

      <Section title="Các bước đã chạy" badge={`${detail.nodes.length}`}>
        {detail.nodes.length === 0 ? (
          <div className="text-xs text-ink-mute">Dữ liệu cũ chưa ghi danh sách bước xử lý.</div>
        ) : (
          <ol className="space-y-1">
            {detail.nodes.map((n, i) => (
              <li key={i} className="grid grid-cols-[1.5rem_minmax(0,1fr)_8rem_4.5rem] items-center gap-2 text-xs">
                <span className="text-ink-mute tabular-nums">{i + 1}.</span>
                <span className="truncate text-ink">
                  {n.scope === "uc03" && <span className="text-ink-mute">Tra cứu › </span>}
                  {n.scope === "staff_review" && <span className="text-ink-mute">Sau duyệt › </span>}
                  {NODE_LABELS[n.node] ?? "Bước xử lý"}
                  {n.status && n.status !== "success" && (
                    <span className="ml-1"><StatusPill state={n.status === "error" ? "fail" : "warn"} label={n.status} /></span>
                  )}
                </span>
                <span className="h-2 rounded-full bg-surface-subtle overflow-hidden">
                  <span className="block h-full bg-accent/80 rounded-full" style={{ width: `${((n.latency_ms ?? 0) / maxNode) * 100}%` }} />
                </span>
                <span className="text-right tabular-nums text-ink-mute">{n.latency_ms !== undefined ? `${n.latency_ms} ms` : ""}</span>
              </li>
            ))}
          </ol>
        )}
      </Section>

      <Section title="Phân loại ý định">
        {detail.classification ? <JsonBlock value={detail.classification} /> : <div className="text-xs text-ink-mute">Không có (lượt đang chờ xác nhận ghi bỏ qua bước phân loại).</div>}
      </Section>

      {retrieval && (
        <Section title="Đoạn truy xuất">
          {retrieval.no_info && <div className="text-xs mb-2"><StatusPill state="warn" label="Không có thông tin trong kho" /> {retrieval.reason}</div>}
          <table className="w-full text-xs">
            <thead className="text-ink-mute text-left">
              <tr>
                <th className="py-1 font-semibold">Tài liệu</th>
                <th className="py-1 font-semibold">Phiên bản</th>
                <th className="py-1 font-semibold">Mục</th>
                <th className="py-1 font-semibold text-right">Điểm</th>
              </tr>
            </thead>
            <tbody>
              {(retrieval.documents ?? []).map((d, i) => (
                <tr key={i} className="border-t border-edgeHair">
                  <td className="py-1 break-all text-ink" title={d.doc_id}>{d.title || d.section || "Tài liệu"}</td>
                  <td className="py-1 text-ink-soft">{d.version ? `v${d.version}` : "—"}</td>
                  <td className="py-1 text-ink-soft">{d.section || "—"}</td>
                  <td className="py-1 text-right tabular-nums text-ink">{d.score ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {(retrieval.citations ?? []).length > 0 && (
            <ul className="mt-2 space-y-1 text-xs text-ink-soft">
              {(retrieval.citations ?? []).map((c, i) => (
                <li key={i}>
                  <b className="text-ink">[{i + 1}]</b> {c.title} · {c.section} {c.quote && <q className="text-ink-mute">{c.quote}</q>}
                </li>
              ))}
            </ul>
          )}
        </Section>
      )}

      {detail.tool_calls.length > 0 && (
        <Section title="Công cụ đã dùng" badge={`${detail.tool_calls.length}`}>
          <div className="space-y-2">
            {detail.tool_calls.map((c, i) => (
              <ToolCallCard key={i} call={c} />
            ))}
          </div>
        </Section>
      )}

      <Section title="Bước xử lý chuyên biệt">
        {detail.skills.length === 0 ? (
          <div className="text-xs text-ink-mute">Không ghi nhận.</div>
        ) : (
          <div className="flex flex-wrap gap-2">
            {detail.skills.map((sk, i) => (
              <span key={i} className="text-xs px-2 py-1 rounded-lg border border-edgeHair text-ink-soft">
                <span className="font-semibold text-ink">{skillLabel(sk.skill)}</span>
              </span>
            ))}
          </div>
        )}
      </Section>

      <Section title="Kiểm duyệt" badge="Tự động + nhân viên">
        <div className="space-y-2 text-xs text-ink-soft">
          <div className="flex flex-wrap gap-4">
            <span>Kiểm duyệt tự động: {detail.review.uc08_verdict ? <b className="text-ink">{REVIEW_VERDICT_LABELS[detail.review.uc08_verdict] ?? "Đã kiểm tra"}</b> : "—"}</span>
            <span>Nhân viên duyệt: {detail.review.staff_status ? <b className="text-ink">{REVIEW_STATUS_LABELS[detail.review.staff_status] ?? "Đã xử lý"}</b> : "không cần"}</span>
            {detail.review.staff_reason && <span>Lý do: {detail.review.staff_reason}</span>}
          </div>
          {rounds.map((r, i) => (
            <div key={i} className="rounded-lg border border-edgeHair p-2 space-y-1">
              <div className="font-semibold text-ink">
                Vòng {r.round_index ?? i}: {REVIEW_VERDICT_LABELS[r.review?.verdict ?? ""] ?? "Đã kiểm tra"}{" "}
                <span className="text-ink-mute font-normal">{r.reviewer_latency_ms ? `${Math.round(r.reviewer_latency_ms)} ms` : ""}</span>
              </div>
              {r.draft && <div className="text-ink-soft">Bản nháp: {r.draft}</div>}
              {(r.review?.findings ?? []).map((f, j) => (
                <div key={j} className="pl-2 border-l-2 border-status-high">
                  <b>{REVIEW_RULE_LABELS[f.rule ?? ""] ?? "Quy tắc"}</b> ({SEVERITY_LABELS[f.severity ?? ""] ?? "Mức độ"}): {f.message} {f.span && <q className="text-ink-mute">{f.span}</q>}
                </div>
              ))}
              {r.revised_draft && <div className="text-ink-soft">Viết lại: {r.revised_draft}</div>}
            </div>
          ))}
        </div>
      </Section>

      <Section title="Lượng xử lý & chi phí">
        <table className="w-full text-xs">
          <thead className="text-ink-mute text-left">
            <tr>
              <th className="py-1 font-semibold">Nguồn xử lý</th>
              <th className="py-1 font-semibold text-right">Đầu vào</th>
              <th className="py-1 font-semibold text-right">Đầu ra</th>
              <th className="py-1 font-semibold text-right">Tổng</th>
              <th className="py-1 font-semibold text-right">Chi phí</th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {detail.tokens.sources.map((src, i) => (
              <tr key={i} className="border-t border-edgeHair text-ink-soft">
                <td className="py-1">
                  {src.source}
                  {src.llm_calls ? <span className="text-ink-mute"> · {src.llm_calls} lượt gọi AI</span> : null}
                </td>
                <td className="py-1 text-right">{formatNumber(src.prompt_tokens)}</td>
                <td className="py-1 text-right">{formatNumber(src.completion_tokens)}</td>
                <td className="py-1 text-right">{formatNumber(src.total_tokens)}</td>
                <td className="py-1 text-right">{formatUsd(src.estimated_cost_usd)}</td>
              </tr>
            ))}
            <tr className="border-t border-edgeStrong font-semibold text-ink">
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
              <div className="text-xs text-ink-soft">
                <b className="text-ink">Bộ nhớ hội thoại:</b> nạp {detail.memory.history_turns ?? 0} tin nhắn trước
              </div>
            )}
            {detail.compaction && <div><div className="text-[10px] font-semibold text-ink-mute">Tóm tắt ngữ cảnh</div><JsonBlock value={detail.compaction} /></div>}
            {detail.ticket_branch.length > 0 && <div><div className="text-[10px] font-semibold text-ink-mute">Ticket</div><JsonBlock value={detail.ticket_branch} /></div>}
            {detail.money_guard && <div><div className="text-[10px] font-semibold text-ink-mute">Chặn hứa tiền</div><JsonBlock value={detail.money_guard} /></div>}
            {detail.confirmations.length > 0 && <div><div className="text-[10px] font-semibold text-ink-mute">Xác nhận ghi</div><JsonBlock value={detail.confirmations} /></div>}
          </div>
        </Section>
      )}

      {detail.errors.length > 0 && (
        <Section title="Lỗi">
          {detail.errors.map((e, i) => (
            <div key={i} className="text-xs text-status-urgent font-mono">{e}</div>
          ))}
        </Section>
      )}

      <Section title="Dữ liệu gốc">
        <button
          className="cursor-pointer rounded text-xs font-medium text-accent-ink hover:text-accent-hover hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40"
          onClick={() => setShowRaw(!showRaw)}
        >
          {showRaw ? "Ẩn" : `Xem ${detail.raw.length} dòng dữ liệu gốc`}
        </button>
        {showRaw && <div className="mt-2"><JsonBlock value={detail.raw} max={200000} /></div>}
      </Section>
    </div>
  );
}
