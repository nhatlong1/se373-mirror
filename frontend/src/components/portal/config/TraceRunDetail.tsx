"use client";

import React, { useEffect, useRef, useState } from "react";
import { Check, Copy, ExternalLink } from "lucide-react";
import { TechnicalDetailsDisclosure } from "@/components/ui/TechnicalDetailsDisclosure";
import { TRACE_FLAG_LABELS } from "@/config/labels";
import {
  TraceCompactionInfo,
  TraceFastPath,
  TraceFlag,
  TraceNode,
  TraceRouting,
  TraceRunDetail as Detail,
  TraceToolCall,
} from "@/types/portalConfig";
import { Notice, StatusPill, formatDateTime, formatNumber, formatUsd } from "./shared";
import {
  REVIEW_INTENT_LABELS,
  REVIEW_RULE_LABELS,
  REVIEW_STATUS_LABELS,
  REVIEW_VERDICT_LABELS,
  SEVERITY_LABELS,
  getDeliveryKindLabel,
  getDeliveryStatusMeta,
  getReviewIntentLabel,
  getRunStatusMeta,
  getSendReasonLabel,
  getToolResultStatusLabel,
  skillLabel,
  toolLabel,
  getUseCaseLabel,
} from "@/config/portalLabels";

const NODE_LABELS: Record<string, string> = {
  load_context: "Nạp ngữ cảnh hội thoại",
  classify: "Phân loại ý định",
  uc01_reply: "Trả lời trực tiếp",
  fast_reply: "Trả lời nhanh bằng mẫu",
  multi_intent: "Xử lý lần lượt nhiều yêu cầu",
  uc02: "Trả lời câu hỏi thường gặp có trích dẫn",
  uc03: "Tra cứu & tạo ticket",
  uc08_review: "Kiểm tra bản nháp",
  check_review: "Kiểm tra cần nhân viên duyệt",
  open_review: "Mở yêu cầu duyệt",
  await_review: "Chờ nhân viên duyệt",
  deliver: "Gửi câu trả lời",
};

// Where the turn went at each fork (backend: BizCareOrchestrator._route / _after_check_review)
const ROUTE_LABELS: Record<string, string> = {
  classify: "Phân loại ý định",
  uc01_reply: "Trả lời trực tiếp",
  fast_reply: "Trả lời nhanh bằng mẫu",
  multi_intent: "Xử lý lần lượt nhiều yêu cầu",
  uc02: "Hỏi đáp có trích dẫn",
  uc03: "Tra cứu & tạo ticket",
  open_review: "Chuyển nhân viên duyệt",
  deliver: "Gửi cho khách",
};

// Keys of each step's input / output summary (backend: agents/orchestrator/trace_steps.py)
const FIELD_LABELS: Record<string, string> = {
  message: "Tin nhắn",
  draft: "Bản nháp",
  reply: "Câu trả lời",
  primary_intent: "Ý định chính",
  intents: "Các ý định",
  route: "Hướng xử lý",
  missing_fields: "Còn thiếu",
  sentiment: "Cảm xúc",
  confidence: "Độ tin cậy",
  plan_steps: "Số bước kế hoạch",
  direct_reply: "Tự trả lời",
  fast_path: "Trả lời nhanh",
  query: "Câu truy vấn",
  no_info: "Không có thông tin",
  reason: "Lý do",
  attempts: "Số lần thử",
  chunks: "Số đoạn truy xuất",
  citations: "Số trích dẫn",
  tool_calls: "Số lần gọi công cụ",
  tool_statuses: "Kết quả công cụ",
  awaiting_confirmation: "Đang chờ khách xác nhận",
  ungrounded_facts: "Thông tin chưa khớp dữ liệu",
  workspace_unavailable: "Hệ thống của tiệm tạm lỗi",
  groups_executed: "Nhóm đã xử lý",
  verdict: "Kết luận",
  rounds_used: "Số vòng sửa",
  findings: "Số lỗi phát hiện",
  revised: "Đã sửa bản nháp",
  used_fallback: "Dùng câu trả lời an toàn",
  needs_staff_review: "Cần nhân viên duyệt",
  agent_halted: "Đã dừng agent",
  review_id: "Mã yêu cầu duyệt",
  decision: "Quyết định",
  note: "Ghi chú",
  staff_decision: "Quyết định của nhân viên",
};

// Tool result statuses that mean the tool did its job (backend: tools/result.py)
const OK_TOOL_STATUSES = new Set(["ok", "done", "sent", "confirmation_required", "pending_approval"]);

const FAST_PATH_KIND_LABELS: Record<string, string> = {
  unsupported: "Chưa hỗ trợ",
  meta_down: "Hệ thống tạm lỗi",
};

function formatFastPathBadge(fastPath?: TraceFastPath | null): { text: string; title: string } | null {
  if (!fastPath) return null;
  if (fastPath.used === false && !fastPath.kind && !fastPath.tool) return null;

  const parts: string[] = [];
  if (fastPath.kind) {
    const normalized = fastPath.kind.trim().toLowerCase();
    const kindLabel = FAST_PATH_KIND_LABELS[normalized] ?? REVIEW_INTENT_LABELS[normalized] ?? fastPath.kind;
    parts.push(kindLabel);
  }
  if (fastPath.tool) {
    parts.push(toolLabel(fastPath.tool));
  }
  if (fastPath.intent) {
    const intentLabel = getReviewIntentLabel(fastPath.intent);
    if (!parts.includes(intentLabel)) {
      parts.push(intentLabel);
    }
  }
  if (typeof fastPath.confidence === "number" && !Number.isNaN(fastPath.confidence)) {
    const pct = fastPath.confidence <= 1 ? Math.round(fastPath.confidence * 100) : Math.round(fastPath.confidence);
    parts.push(`${pct}%`);
  }
  if (Array.isArray(fastPath.skipped) && fastPath.skipped.length > 0) {
    const skippedLabels = fastPath.skipped.map((step) => NODE_LABELS[step] ?? step).join(", ");
    parts.push(`bỏ qua ${skippedLabels}`);
  }

  if (parts.length === 0 && !fastPath.used) return null;

  const text = parts.length > 0 ? `Trả lời nhanh: ${parts.join(" · ")}` : "Trả lời nhanh";
  return { text, title: JSON.stringify(fastPath) };
}

function formatCallLatency(ms?: number | null): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) return "—";
  return `${formatNumber(Math.round(ms))} ms`;
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function CompactionSummaryBlock({ compaction }: { compaction: TraceCompactionInfo }) {
  const rejectedReason = typeof compaction.rejected === "string" ? compaction.rejected.trim() : "";
  const isRejected = rejectedReason.length > 0 || compaction.rejected === true;
  const isCompacted = compaction.compacted === true;
  const summaryPreview = typeof compaction.summary === "string" ? compaction.summary.trim() : "";

  const hasBefore = isFiniteNumber(compaction.messages_before);
  const hasAfter = isFiniteNumber(compaction.messages_after);
  const hasTurn = isFiniteNumber(compaction.turn);
  const hasLatency = isFiniteNumber(compaction.latency_ms);

  const metaParts: string[] = [];
  if (hasBefore && hasAfter) {
    metaParts.push(`${formatNumber(compaction.messages_before)} → ${formatNumber(compaction.messages_after)} tin nhắn`);
  } else if (hasBefore) {
    metaParts.push(`${formatNumber(compaction.messages_before)} tin nhắn trước`);
  } else if (hasAfter) {
    metaParts.push(`${formatNumber(compaction.messages_after)} tin nhắn sau`);
  }
  if (hasTurn) {
    metaParts.push(`Lượt ${formatNumber(compaction.turn)}`);
  }
  if (hasLatency) {
    metaParts.push(`Độ trễ: ${formatCallLatency(compaction.latency_ms)}`);
  }

  if (isRejected) {
    return (
      <Notice kind="warning">
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <StatusPill state="warn" label="Từ chối nén ngữ cảnh" />
            {metaParts.length > 0 && (
              <span className="text-xs text-ink-soft tabular-nums">{metaParts.join(" · ")}</span>
            )}
          </div>
          <p className="text-xs text-ink break-words">
            <strong className="font-semibold">Lý do:</strong>{" "}
            {rejectedReason || "Nén ngữ cảnh bị từ chối."}
          </p>
        </div>
      </Notice>
    );
  }

  if (isCompacted) {
    return (
      <div className="rounded-lg border border-edgeHair bg-surface-subtle/60 px-3 py-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <StatusPill state="ok" label="Đã nén ngữ cảnh" />
          {metaParts.length > 0 && (
            <span className="text-ink-soft tabular-nums">{metaParts.join(" · ")}</span>
          )}
        </div>
        {summaryPreview && (
          <p className="mt-1.5 text-xs text-ink-soft break-words line-clamp-3">
            <strong className="font-semibold text-ink">Tóm tắt:</strong> {summaryPreview}
          </p>
        )}
      </div>
    );
  }

  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-ink-soft">
      <StatusPill state="na" label="Chưa nén ngữ cảnh" />
      {metaParts.length > 0 && <span className="tabular-nums">{metaParts.join(" · ")}</span>}
    </div>
  );
}

export { TRACE_FLAG_LABELS };

export function TraceFlagBadges({ flags }: { flags?: TraceFlag[] }) {
  if (!flags || flags.length === 0) return null;
  return (
    <span className="inline-flex flex-wrap gap-1">
      {flags.map((f) => {
        const meta = TRACE_FLAG_LABELS[f];
        return meta ? <StatusPill key={f} state={meta.tone} label={meta.label} /> : null;
      })}
    </span>
  );
}

function formatValue(value: unknown): string {
  if (value === true) return "có";
  if (value === false) return "không";
  if (Array.isArray(value)) return value.map((v) => (typeof v === "object" ? JSON.stringify(v) : String(v))).join(", ");
  if (value !== null && typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function KeyValues({ title, data }: { title: string; data?: Record<string, unknown> }) {
  const entries = Object.entries(data ?? {});
  if (entries.length === 0) return null;
  return (
    <div>
      <div className="text-[10px] font-semibold text-ink-mute mb-1">{title}</div>
      <dl className="grid grid-cols-[minmax(7rem,auto)_minmax(0,1fr)] gap-x-3 gap-y-0.5 text-xs">
        {entries.map(([k, v]) => (
          <React.Fragment key={k}>
            <dt className="text-ink-mute" title={k}>{FIELD_LABELS[k] ?? k}</dt>
            <dd className="text-ink break-words whitespace-pre-wrap">{formatValue(v)}</dd>
          </React.Fragment>
        ))}
      </dl>
    </div>
  );
}

/** ok | warn (worth a look: staff review, reviewer changed / blocked, no info, tool problem) | fail */
function stepTone(n: TraceNode): "ok" | "warn" | "fail" {
  if (n.status === "error") return "fail";
  if (n.status === "paused") return "warn";
  const out = n.summary?.output ?? {};
  const toolStatuses = Array.isArray(out.tool_statuses) ? (out.tool_statuses as string[]) : [];
  if (out.workspace_unavailable || toolStatuses.some((st) => !OK_TOOL_STATUSES.has(st))) return "fail";
  if (typeof out.verdict === "string" && out.verdict !== "approve") return "fail";
  if (
    out.needs_staff_review ||
    out.revised ||
    out.no_info ||
    out.used_fallback ||
    (Array.isArray(out.ungrounded_facts) && out.ungrounded_facts.length > 0)
  ) {
    return "warn";
  }
  return "ok";
}

const TONE_LABEL = { warn: "Cần xem", fail: "Lỗi" } as const;

function StepItem({
  index,
  node,
  routing,
  maxLatency,
}: {
  index: number;
  node: TraceNode;
  routing: TraceRouting[];
  maxLatency: number;
}) {
  const tone = stepTone(node);
  const hasBody = Boolean(node.summary?.input || node.summary?.output || node.error || routing.length > 0);
  const [open, setOpen] = useState(tone !== "ok");
  return (
    <li
      className={
        tone === "fail"
          ? "rounded-lg border border-status-urgent/40 bg-status-urgent/5"
          : tone === "warn"
            ? "rounded-lg border border-status-high/40 bg-status-high/5"
            : "rounded-lg border border-edgeHair"
      }
    >
      <button
        type="button"
        onClick={() => hasBody && setOpen(!open)}
        aria-expanded={hasBody ? open : undefined}
        className="grid w-full grid-cols-[1rem_1.5rem_minmax(0,1fr)_7rem_4.5rem] items-center gap-2 px-2 py-1.5 text-left text-xs bizcare-focus"
      >
        <span className="text-ink-mute">{hasBody ? (open ? "▾" : "▸") : ""}</span>
        <span className="text-ink-mute tabular-nums">{index}.</span>
        <span className="truncate text-ink">
          {node.scope === "uc03" && <span className="text-ink-mute">Tra cứu › </span>}
          {node.scope === "staff_review" && <span className="text-ink-mute">Sau duyệt › </span>}
          {NODE_LABELS[node.node] ?? "Bước xử lý"}
          {tone !== "ok" && (
            <span className="ml-1">
              <StatusPill state={tone} label={node.status === "paused" ? "chờ duyệt" : TONE_LABEL[tone]} />
            </span>
          )}
        </span>
        <span className="h-2 rounded-full bg-surface-subtle overflow-hidden">
          <span
            className="block h-full bg-accent/80 rounded-full"
            style={{ width: `${((node.latency_ms ?? 0) / maxLatency) * 100}%` }}
          />
        </span>
        <span className="text-right tabular-nums text-ink-mute">
          {node.latency_ms !== undefined ? `${node.latency_ms} ms` : ""}
        </span>
      </button>
      {open && hasBody && (
        <div className="space-y-2 border-t border-edgeHair px-3 py-2 pl-9">
          <div className="grid gap-3 md:grid-cols-2">
            <KeyValues title="Đầu vào" data={node.summary?.input} />
            <KeyValues title="Kết quả" data={node.summary?.output} />
          </div>
          {node.error && <div className="font-mono text-[11px] text-status-urgent">{node.error}</div>}
          {routing.map((r, i) => (
            <div key={i} className="text-xs text-ink-soft">
              <span className="font-semibold text-ink">→ Rẽ sang: {ROUTE_LABELS[r.route] ?? r.route}</span>
              <span className="text-ink-mute"> · {r.reason}</span>
            </div>
          ))}
        </div>
      )}
    </li>
  );
}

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
          type="button"
          aria-expanded={full}
          className="mt-1 cursor-pointer rounded text-[11px] font-medium text-accent-ink hover:text-accent-hover hover:underline bizcare-focus"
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
  const output = (call.output && typeof call.output === "object" ? call.output : {}) as {
    status?: string;
    attempts?: number;
  };
  const resultStatus = output.status;
  const isSkippedResult =
    typeof resultStatus === "string" && resultStatus.trim().toLowerCase() === "skipped";
  const failed =
    call.status === "error" ||
    (resultStatus !== undefined && !OK_TOOL_STATUSES.has(resultStatus) && !isSkippedResult);
  const retries = typeof output.attempts === "number" && output.attempts > 1 ? output.attempts - 1 : 0;
  const [open, setOpen] = useState(failed);
  const rawStatus = resultStatus ?? call.status ?? (failed ? "error" : "ok");
  const isSkipped = !failed && rawStatus.trim().toLowerCase() === "skipped";
  const statusState = failed ? "fail" : isSkipped ? "warn" : "ok";
  const hasMetadata =
    call.metadata !== null &&
    call.metadata !== undefined &&
    typeof call.metadata === "object" &&
    !Array.isArray(call.metadata) &&
    Object.keys(call.metadata).length > 0;
  return (
    <div className="rounded-lg border border-edgeHair">
      <button type="button" onClick={() => setOpen(!open)} className="w-full flex items-center gap-2 px-3 py-2 text-left text-xs motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle bizcare-focus" aria-expanded={open}>
        <span className="text-ink-mute">{open ? "▾" : "▸"}</span>
        <span className="font-semibold text-ink" title={call.tool_name}>{toolLabel(call.tool_name)}</span>
        <StatusPill state={statusState} label={getToolResultStatusLabel(rawStatus, failed)} />
        {retries > 0 && <StatusPill state="warn" label={`gọi lại ${retries} lần`} />}
        <span className="ml-auto text-ink-mute tabular-nums">{call.latency_ms !== undefined ? `${call.latency_ms} ms` : ""}</span>
      </button>
      {open && (
        <div className="px-3 pb-3">
          <TechnicalDetailsDisclosure>
            <div className="space-y-2">
              <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-ink-mute">
                <span>Công cụ: <code className="font-mono text-ink">{call.tool_name}</code></span>
                <span>Mã trạng thái: <code className="font-mono text-ink">{rawStatus}</code></span>
              </div>
              <div className="grid md:grid-cols-2 gap-2">
                <div>
                  <div className="text-[10px] font-semibold text-ink-mute mb-1">Tham số</div>
                  <JsonBlock value={call.arguments} />
                </div>
                <div>
                  <div className="text-[10px] font-semibold text-ink-mute mb-1">Kết quả</div>
                  <JsonBlock value={call.error ?? call.output} />
                </div>
              </div>
              {hasMetadata && (
                <div>
                  <div className="text-[10px] font-semibold text-ink-mute mb-1">Siêu dữ liệu chẩn đoán</div>
                  <JsonBlock value={call.metadata} />
                </div>
              )}
            </div>
          </TechnicalDetailsDisclosure>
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

function isSafeHttpUrl(url: string | null | undefined): url is string {
  if (!url || typeof url !== "string") return false;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

export function TraceRunDetail({ detail }: { detail: Detail }) {
  const s = detail.summary;
  const [showRaw, setShowRaw] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const langfuseTraceId = detail.langfuse_trace_id ?? s.langfuse_trace_id ?? null;
  const rawLangfuseUrl = detail.langfuse_url ?? s.langfuse_url ?? null;
  const langfuseUrl = isSafeHttpUrl(rawLangfuseUrl) ? rawLangfuseUrl : null;
  const copiedLangfuseId = copiedId !== null && copiedId === langfuseTraceId;

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        clearTimeout(copyTimerRef.current);
        copyTimerRef.current = null;
      }
    };
  }, []);

  const handleCopyLangfuseId = async () => {
    if (!langfuseTraceId) return;
    try {
      await navigator.clipboard?.writeText(langfuseTraceId);
      setCopiedId(langfuseTraceId);
      if (copyTimerRef.current !== null) {
        clearTimeout(copyTimerRef.current);
      }
      copyTimerRef.current = setTimeout(() => {
        setCopiedId(null);
        copyTimerRef.current = null;
      }, 2000);
    } catch {
      // Clipboard API may be unavailable in restricted contexts.
    }
  };
  const maxNode = Math.max(1, ...detail.nodes.map((n) => n.latency_ms ?? 0));
  const rounds = (detail.reviewer?.rounds ?? []) as Round[];
  const retrieval = detail.retrieval;
  const routing = detail.routing ?? [];
  const deliveries = detail.deliveries ?? [];
  const flags = s.flags ?? [];
  const firstDraft = rounds[0]?.draft;
  const finalReply = detail.reviewer?.final_reply;
  const reviewerChanged = Boolean(firstDraft && finalReply && firstDraft !== finalReply);
  const docs = retrieval?.documents ?? [];
  const hasSparse = docs.some((d) => d.sparse_score !== undefined && d.sparse_score !== null);
  const runStatusMeta = getRunStatusMeta(s.status);
  const fastPathBadge = formatFastPathBadge(detail.fast_path);
  const embeddingCalls = detail.embedding_calls ?? [];
  const llmCalls = detail.llm_calls ?? [];
  const llmErrors = detail.llm_errors ?? [];
  const hasEmbeddingCostRow =
    (detail.tokens.embedding_tokens !== undefined && detail.tokens.embedding_tokens > 0) ||
    (detail.tokens.embedding_cost_usd !== undefined && detail.tokens.embedding_cost_usd > 0);
  const unpricedModels = detail.tokens.unpriced_models ?? [];
  const hasLlmDiagnostics = llmErrors.length > 0 || llmCalls.length > 0 || embeddingCalls.length > 0;
  const diagnosticBadgeParts: string[] = [];
  if (llmErrors.length > 0) diagnosticBadgeParts.push(`${llmErrors.length} lỗi LLM`);
  if (llmCalls.length > 0) diagnosticBadgeParts.push(`${llmCalls.length} LLM`);
  if (embeddingCalls.length > 0) diagnosticBadgeParts.push(`${embeddingCalls.length} embedding`);
  const diagnosticDisclosureParts: string[] = [];
  if (llmCalls.length > 0) diagnosticDisclosureParts.push(`${llmCalls.length} lượt gọi LLM`);
  if (embeddingCalls.length > 0) diagnosticDisclosureParts.push(`${embeddingCalls.length} lượt gọi embedding`);

  return (
    <div className="space-y-4 text-sm">
      <header className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-semibold text-ink" title={s.run_id}>Lượt xử lý</span>
          <StatusPill state={runStatusMeta.tone} label={runStatusMeta.label} />
          {fastPathBadge && (
            <span
              title={fastPathBadge.title}
              className="inline-flex items-center rounded-md border border-accent/30 bg-accent-soft px-2 py-0.5 text-[11px] font-medium text-accent-ink"
            >
              {fastPathBadge.text}
            </span>
          )}
          {s.use_cases.map((uc) => (
            <span key={uc} className="text-[10px] font-semibold px-1.5 py-0.5 rounded border border-edgeHair bg-surface-subtle text-ink-soft">
              {getUseCaseLabel(uc)}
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
        {langfuseTraceId && (
          <div className="flex flex-wrap items-center gap-2 text-xs text-ink-soft">
            <span className="text-ink-mute">Langfuse Trace ID:</span>
            <code className="rounded border border-edgeHair bg-surface-subtle px-1.5 py-0.5 font-mono text-[11px] text-ink break-all">
              {langfuseTraceId}
            </code>
            <button
              type="button"
              onClick={handleCopyLangfuseId}
              aria-label="Sao chép Langfuse Trace ID"
              className="inline-flex items-center gap-1 rounded border border-edgeHair bg-surface-subtle px-2 py-0.5 text-[11px] font-medium text-ink-soft transition-colors hover:bg-surface-hover hover:text-ink"
            >
              {copiedLangfuseId ? (
                <>
                  <Check className="h-3 w-3 text-status-success" strokeWidth={2} aria-hidden="true" />
                  <span>Đã sao chép</span>
                </>
              ) : (
                <>
                  <Copy className="h-3 w-3" strokeWidth={1.8} aria-hidden="true" />
                  <span>Sao chép</span>
                </>
              )}
            </button>
            {langfuseUrl && (
              <a
                href={langfuseUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 rounded border border-accent/30 bg-accent-soft px-2 py-0.5 text-[11px] font-medium text-accent-ink hover:underline"
              >
                <span>Mở trên Langfuse</span>
                <ExternalLink className="h-3 w-3" strokeWidth={1.8} aria-hidden="true" />
              </a>
            )}
          </div>
        )}
        {flags.length > 0 && (
          <div
            role="note"
            className="flex flex-wrap items-center gap-2 rounded-lg border border-status-high/40 bg-status-high/5 px-3 py-2 text-xs text-ink-soft"
          >
            <b className="text-ink">Cần chú ý:</b>
            <TraceFlagBadges flags={flags} />
            {detail.review.staff_reason && <span>Lý do chuyển duyệt: {detail.review.staff_reason}</span>}
          </div>
        )}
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
          <>
            <p className="mb-2 text-[11px] text-ink-mute">
              Bấm vào từng bước để xem đầu vào, kết quả và lý do rẽ nhánh. Bước cần chú ý được mở sẵn.
            </p>
            <ol className="space-y-1">
              {detail.nodes.map((n, i) => (
                <StepItem
                  key={i}
                  index={i + 1}
                  node={n}
                  maxLatency={maxNode}
                  routing={n.scope === "uc03" ? [] : routing.filter((r) => r.after === n.node)}
                />
              ))}
            </ol>
          </>
        )}
      </Section>

      <Section title="Phân loại ý định">
        {detail.classification ? (
          <div className="space-y-2">
            {typeof detail.classification.primary_intent === "string" && (
              <div className="text-xs text-ink-soft">
                <b className="text-ink">Ý định chính:</b> {getReviewIntentLabel(detail.classification.primary_intent)}
              </div>
            )}
            <TechnicalDetailsDisclosure>
              <JsonBlock value={detail.classification} />
            </TechnicalDetailsDisclosure>
          </div>
        ) : (
          <div className="text-xs text-ink-mute">Không có (lượt đang chờ xác nhận ghi bỏ qua bước phân loại).</div>
        )}
      </Section>

      {retrieval && (
        <Section title="Đoạn truy xuất" badge={`${docs.length}`}>
          {retrieval.query && (
            <div className="mb-2 text-xs text-ink-soft">
              <b className="text-ink">Câu truy vấn:</b> {retrieval.query}
              {retrieval.attempts && retrieval.attempts > 1 ? (
                <span className="ml-2">
                  <StatusPill state="warn" label={`trả lời ${retrieval.attempts} lần`} />
                </span>
              ) : null}
            </div>
          )}
          {retrieval.no_info && <div className="text-xs mb-2"><StatusPill state="warn" label="Không có thông tin trong kho" /> {retrieval.reason}</div>}
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <caption className="sr-only">Tài liệu được truy xuất</caption>
              <thead className="text-ink-mute text-left">
                <tr>
                  <th scope="col" className="py-1 font-semibold">Tài liệu</th>
                  <th scope="col" className="py-1 font-semibold">Phiên bản</th>
                  <th scope="col" className="py-1 font-semibold">Mục</th>
                  <th scope="col" className="py-1 font-semibold text-right" title="Thứ hạng sau khi gộp tìm kiếm ngữ nghĩa và từ khóa">Hạng</th>
                  <th scope="col" className="py-1 font-semibold text-right" title="Độ tương đồng ngữ nghĩa">Độ tương đồng</th>
                  {hasSparse && <th scope="col" className="py-1 font-semibold text-right">Từ khóa</th>}
                  <th scope="col" className="py-1 font-semibold">Trích nguyên văn</th>
                </tr>
              </thead>
              <tbody>
                {docs.map((d, i) => (
                  <tr key={i} className="border-t border-edgeHair">
                    <td className="py-1 break-all text-ink" title={d.doc_id}>
                      {d.source_url ? (
                        <a href={d.source_url} target="_blank" rel="noreferrer" className="text-accent-ink hover:underline">
                          {d.title || d.section || "Tài liệu"}
                        </a>
                      ) : (
                        d.title || d.section || "Tài liệu"
                      )}
                    </td>
                    <td className="py-1 text-ink-soft">{d.version ? `v${d.version}` : "—"}</td>
                    <td className="py-1 text-ink-soft">
                      {d.section || "—"}
                      {d.chunk_index !== undefined && d.chunk_index !== null && (
                        <span className="text-ink-mute"> · đoạn {d.chunk_index}</span>
                      )}
                    </td>
                    <td className="py-1 text-right tabular-nums text-ink-soft">
                      {d.fused_rank !== undefined && d.fused_rank !== null ? `#${d.fused_rank + 1}` : "—"}
                    </td>
                    <td className="py-1 text-right tabular-nums text-ink">{d.dense_score ?? d.score ?? "—"}</td>
                    {hasSparse && <td className="py-1 text-right tabular-nums text-ink-soft">{d.sparse_score ?? "—"}</td>}
                    <td className="py-1 text-ink-soft">
                      {d.show_quote === false ? "ẩn" : d.show_quote === true ? "hiện" : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {(retrieval.citations ?? []).length > 0 && (
            <ul className="mt-2 space-y-1 text-xs text-ink-soft">
              {(retrieval.citations ?? []).map((c, i) => (
                <li key={i}>
                  <b className="text-ink">[{i + 1}]</b>{" "}
                  {c.source_url ? (
                    <a href={c.source_url} target="_blank" rel="noreferrer" className="text-accent-ink hover:underline">
                      {c.title}
                    </a>
                  ) : (
                    c.title
                  )}{" "}
                  · {c.section}{" "}
                  {c.show_quote === false ? (
                    <i className="text-ink-mute">(đoạn trích bị ẩn theo cài đặt tài liệu)</i>
                  ) : (
                    c.quote && <q className="text-ink-mute">{c.quote}</q>
                  )}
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

      {deliveries.length > 0 && (
        <Section title="Gửi qua Messenger" badge={`${deliveries.length}`}>
          <ul className="space-y-2">
            {deliveries.map((d, i) => {
              const statusMeta = getDeliveryStatusMeta(d.status);
              const kindLabel = getDeliveryKindLabel(d.kind);
              const reasonLabel = getSendReasonLabel(d.reason);
              const messageIds = d.message_ids ?? [];
              return (
                <li
                  key={i}
                  className="rounded-lg border border-edgeHair bg-surface-subtle/50 px-3 py-2 text-xs space-y-1.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusPill state={statusMeta.state} label={statusMeta.label} />
                      <span className="font-semibold text-ink">{kindLabel}</span>
                      {reasonLabel && (
                        <span className="rounded border border-edgeHair bg-surface px-1.5 py-0.5 text-[11px] text-ink-soft">
                          {reasonLabel}
                        </span>
                      )}
                    </div>
                    <span className="tabular-nums text-[11px] text-ink-mute">
                      {formatDateTime(d.timestamp)}
                    </span>
                  </div>
                  {d.detail && (
                    <div className="text-ink-soft break-words">{d.detail}</div>
                  )}
                  {messageIds.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-ink-mute">
                      <span>Mã tin nhắn:</span>
                      {messageIds.map((mid) => (
                        <code
                          key={mid}
                          className="rounded border border-edgeHair bg-surface px-1.5 py-0.5 font-mono text-[10.5px] text-ink break-all"
                        >
                          {mid}
                        </code>
                      ))}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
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
          {reviewerChanged && (
            <div className="grid gap-2 md:grid-cols-2">
              <div className="rounded-lg border border-edgeHair bg-surface-subtle px-3 py-2">
                <div className="text-[10px] font-semibold text-ink-mute mb-1">Trước kiểm duyệt</div>
                <div className="text-ink-soft whitespace-pre-wrap">{firstDraft}</div>
              </div>
              <div className="rounded-lg border border-status-high/40 bg-status-high/5 px-3 py-2">
                <div className="text-[10px] font-semibold text-ink-mute mb-1">Sau kiểm duyệt (gửi khách)</div>
                <div className="text-ink whitespace-pre-wrap">{finalReply}</div>
              </div>
            </div>
          )}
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
        <div className="space-y-2.5">
          {detail.tokens.has_unpriced_model && (
            <Notice kind="warning">
              {unpricedModels.length > 0 ? (
                <>
                  Chi phí ước tính chưa đầy đủ vì thiếu bảng giá cho mô hình:{" "}
                  <span className="inline-flex flex-wrap gap-1 align-middle">
                    {unpricedModels.map((model) => (
                      <code
                        key={model}
                        className="rounded border border-status-high/35 bg-surface px-1.5 py-0.5 font-mono text-[11px] text-ink"
                      >
                        {model}
                      </code>
                    ))}
                  </span>
                </>
              ) : (
                "Chi phí ước tính chưa đầy đủ vì có mô hình chưa được cấu hình bảng giá."
              )}
            </Notice>
          )}
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <caption className="sr-only">Lượng xử lý và chi phí theo nguồn</caption>
              <thead className="text-ink-mute text-left">
                <tr>
                  <th scope="col" className="py-1 font-semibold">Nguồn xử lý</th>
                  <th scope="col" className="py-1 font-semibold text-right">Đầu vào</th>
                  <th scope="col" className="py-1 font-semibold text-right">Đầu ra</th>
                  <th scope="col" className="py-1 font-semibold text-right">Tổng</th>
                  <th scope="col" className="py-1 font-semibold text-right">Chi phí</th>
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
                {hasEmbeddingCostRow && (
                  <tr className="border-t border-edgeHair text-ink-soft">
                    <td className="py-1">
                      Embedding
                      {embeddingCalls.length > 0 ? (
                        <span className="text-ink-mute"> · {embeddingCalls.length} lượt gọi</span>
                      ) : null}
                    </td>
                    <td className="py-1 text-right">{formatNumber(detail.tokens.embedding_tokens)}</td>
                    <td className="py-1 text-right">—</td>
                    <td className="py-1 text-right">{formatNumber(detail.tokens.embedding_tokens)}</td>
                    <td className="py-1 text-right">{formatUsd(detail.tokens.embedding_cost_usd)}</td>
                  </tr>
                )}
                <tr className="border-t border-edgeStrong font-semibold text-ink">
                  <td className="py-1">Cả lượt</td>
                  <td className="py-1 text-right">{formatNumber(detail.tokens.prompt_tokens)}</td>
                  <td className="py-1 text-right">{formatNumber(detail.tokens.completion_tokens)}</td>
                  <td className="py-1 text-right">{formatNumber(detail.tokens.total_tokens)}</td>
                  <td className="py-1 text-right">{formatUsd(detail.tokens.estimated_cost_usd)}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </Section>

      {hasLlmDiagnostics && (
        <Section title="Chẩn đoán LLM & Embedding" badge={diagnosticBadgeParts.join(" · ") || undefined}>
          <div className="space-y-3">
            {llmErrors.length > 0 && (
              <Notice kind="error">
                <div className="space-y-2">
                  <div className="font-semibold">Lỗi gọi mô hình AI ({llmErrors.length})</div>
                  <ul className="space-y-1.5">
                    {llmErrors.map((err, i) => (
                      <li
                        key={i}
                        className="rounded-md border border-status-urgent/25 bg-surface/80 px-2.5 py-1.5 text-xs text-ink"
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <StatusPill state="fail" label="Lỗi" />
                          <code className="font-mono text-[11px] font-semibold text-ink">
                            {err.model_name || "Không rõ mô hình"}
                          </code>
                          <span className="ml-auto tabular-nums text-[11px] text-ink-mute">
                            {formatCallLatency(err.latency_ms)}
                          </span>
                        </div>
                        {err.error && (
                          <div className="mt-1 font-mono text-[11px] text-status-urgent break-words whitespace-pre-wrap">
                            {err.error}
                          </div>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              </Notice>
            )}

            {(llmCalls.length > 0 || embeddingCalls.length > 0) && (
              <TechnicalDetailsDisclosure
                label={`Chi tiết kỹ thuật (${diagnosticDisclosureParts.join(", ")})`}
              >
                <div className="space-y-4">
                  {llmCalls.length > 0 && (
                    <div className="space-y-1.5">
                      <div className="text-[11px] font-semibold text-ink">
                        Các lượt gọi LLM ({llmCalls.length})
                      </div>
                      <div className="overflow-x-auto">
                        <table className="w-full text-xs">
                          <caption className="sr-only">Chi tiết các lượt gọi LLM</caption>
                          <thead className="text-ink-mute text-left">
                            <tr>
                              <th scope="col" className="py-1 pr-2 font-semibold">Mô hình</th>
                              <th scope="col" className="py-1 pr-2 font-semibold">Trạng thái</th>
                              <th scope="col" className="py-1 px-2 font-semibold text-right">Đầu vào</th>
                              <th scope="col" className="py-1 px-2 font-semibold text-right">Đầu ra</th>
                              <th scope="col" className="py-1 px-2 font-semibold text-right">Tổng</th>
                              <th scope="col" className="py-1 px-2 font-semibold text-right">Độ trễ</th>
                              <th scope="col" className="py-1 pl-2 font-semibold">Lỗi</th>
                            </tr>
                          </thead>
                          <tbody className="tabular-nums">
                            {llmCalls.map((call, i) => {
                              const isError = call.status === "error" || Boolean(call.error);
                              return (
                                <tr key={i} className="border-t border-edgeHair text-ink-soft">
                                  <td className="py-1.5 pr-2 font-mono text-[11px] text-ink">
                                    {call.model_name || "—"}
                                    {call.unpriced_model && (
                                      <span className="ml-1.5 font-sans text-[10px] text-status-high">
                                        (chưa có giá)
                                      </span>
                                    )}
                                  </td>
                                  <td className="py-1.5 pr-2">
                                    <StatusPill
                                      state={isError ? "fail" : "ok"}
                                      label={getToolResultStatusLabel(call.status, isError)}
                                    />
                                  </td>
                                  <td className="py-1.5 px-2 text-right">{formatNumber(call.prompt_tokens)}</td>
                                  <td className="py-1.5 px-2 text-right">{formatNumber(call.completion_tokens)}</td>
                                  <td className="py-1.5 px-2 text-right">{formatNumber(call.total_tokens)}</td>
                                  <td className="py-1.5 px-2 text-right whitespace-nowrap">
                                    {formatCallLatency(call.latency_ms)}
                                  </td>
                                  <td className="py-1.5 pl-2 font-mono text-[11px] text-status-urgent break-words">
                                    {call.error || "—"}
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}

                  {embeddingCalls.length > 0 && (
                    <div className="space-y-1.5">
                      <div className="text-[11px] font-semibold text-ink">
                        Các lượt gọi Embedding ({embeddingCalls.length})
                      </div>
                      <div className="overflow-x-auto">
                        <table className="w-full text-xs">
                          <caption className="sr-only">Chi tiết các lượt gọi embedding</caption>
                          <thead className="text-ink-mute text-left">
                            <tr>
                              <th scope="col" className="py-1 pr-2 font-semibold">Mô hình</th>
                              <th scope="col" className="py-1 pr-2 font-semibold">Thao tác</th>
                              <th scope="col" className="py-1 pr-2 font-semibold">Trạng thái</th>
                              <th scope="col" className="py-1 px-2 font-semibold text-right">Token</th>
                              <th scope="col" className="py-1 px-2 font-semibold text-right">Chi phí</th>
                              <th scope="col" className="py-1 px-2 font-semibold text-right">Độ trễ</th>
                              <th scope="col" className="py-1 pl-2 font-semibold">Lỗi</th>
                            </tr>
                          </thead>
                          <tbody className="tabular-nums">
                            {embeddingCalls.map((call, i) => {
                              const isError = call.status === "error" || Boolean(call.error);
                              const tokens = call.total_tokens ?? call.prompt_tokens;
                              return (
                                <tr key={i} className="border-t border-edgeHair text-ink-soft">
                                  <td className="py-1.5 pr-2 font-mono text-[11px] text-ink">
                                    {call.model_name || "—"}
                                    {call.unpriced_model && (
                                      <span className="ml-1.5 font-sans text-[10px] text-status-high">
                                        (chưa có giá)
                                      </span>
                                    )}
                                  </td>
                                  <td className="py-1.5 pr-2 text-ink-soft">
                                    <span className="font-mono text-[11px]">{call.operation || "—"}</span>
                                    {typeof call.batch_size === "number" && (
                                      <span className="text-ink-mute"> · {call.batch_size} mục</span>
                                    )}
                                  </td>
                                  <td className="py-1.5 pr-2">
                                    <StatusPill
                                      state={isError ? "fail" : "ok"}
                                      label={getToolResultStatusLabel(call.status, isError)}
                                    />
                                  </td>
                                  <td className="py-1.5 px-2 text-right">{formatNumber(tokens)}</td>
                                  <td className="py-1.5 px-2 text-right">{formatUsd(call.estimated_cost_usd)}</td>
                                  <td className="py-1.5 px-2 text-right whitespace-nowrap">
                                    {formatCallLatency(call.latency_ms)}
                                  </td>
                                  <td className="py-1.5 pl-2 font-mono text-[11px] text-status-urgent break-words">
                                    {call.error || "—"}
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}
                </div>
              </TechnicalDetailsDisclosure>
            )}
          </div>
        </Section>
      )}

      {(detail.memory || detail.compaction || detail.ticket_branch.length > 0 || detail.money_guard || detail.confirmations.length > 0) && (
        <Section title="Bộ nhớ, ticket, xác nhận">
          <div className="space-y-2">
            {detail.memory && (
              <div className="text-xs text-ink-soft">
                <b className="text-ink">Bộ nhớ hội thoại:</b> nạp {detail.memory.history_turns ?? 0} tin nhắn trước
              </div>
            )}
            {detail.compaction && <CompactionSummaryBlock compaction={detail.compaction} />}
            {(detail.compaction || detail.ticket_branch.length > 0 || detail.money_guard || detail.confirmations.length > 0) && (
              <TechnicalDetailsDisclosure>
                <div className="grid md:grid-cols-2 gap-2">
                  {detail.compaction && <div><div className="text-[10px] font-semibold text-ink-mute mb-1">Tóm tắt ngữ cảnh</div><JsonBlock value={detail.compaction} /></div>}
                  {detail.ticket_branch.length > 0 && <div><div className="text-[10px] font-semibold text-ink-mute mb-1">Ticket</div><JsonBlock value={detail.ticket_branch} /></div>}
                  {detail.money_guard && <div><div className="text-[10px] font-semibold text-ink-mute mb-1">Chặn hứa tiền</div><JsonBlock value={detail.money_guard} /></div>}
                  {detail.confirmations.length > 0 && <div><div className="text-[10px] font-semibold text-ink-mute mb-1">Xác nhận ghi</div><JsonBlock value={detail.confirmations} /></div>}
                </div>
              </TechnicalDetailsDisclosure>
            )}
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
          type="button"
          aria-expanded={showRaw}
          className="cursor-pointer rounded text-xs font-medium text-accent-ink hover:text-accent-hover hover:underline bizcare-focus"
          onClick={() => setShowRaw(!showRaw)}
        >
          {showRaw ? "Ẩn" : `Xem ${detail.raw.length} dòng dữ liệu gốc`}
        </button>
        {showRaw && <div className="mt-2"><JsonBlock value={detail.raw} max={200000} /></div>}
      </Section>
    </div>
  );
}
