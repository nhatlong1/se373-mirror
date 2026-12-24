"use client";

import { ChevronDown, Search } from "lucide-react";
import React, { useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { LiveBanner } from "@/components/ui/LiveBanner";
import { Spinner } from "@/components/ui/Spinner";
import { TechnicalDetailsDisclosure } from "@/components/ui/TechnicalDetailsDisclosure";
import { RETRIEVAL_METHOD_LABELS, RETRIEVAL_TASK_LABELS } from "@/config/portalLabels";
import { portalKbService } from "@/services/portalKbService";
import {
  KnowledgeQueryMethod,
  KnowledgeQueryResult,
  KnowledgeQueryTask,
  RetrievedChunk,
} from "@/types/portal";

const KNOWLEDGE_QUERY_TASKS: KnowledgeQueryTask[] = [
  "search",
  "qa",
  "factchecking",
  "classification",
  "clustering",
  "similarity",
];

const FIELD =
  "w-full rounded-lg border border-edgeControl bg-surface px-3 py-2 text-xs text-ink placeholder:text-ink-mute motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 hover:border-edgeStrong focus-visible:border-accent bizcare-focus";
const LABEL = "mb-1 block text-[11px] font-semibold text-ink-soft";

function formatScore(value: number): string {
  return value.toFixed(3);
}

function ChunkCard({ chunk }: { chunk: RetrievedChunk }) {
  const meta = chunk.chunk_metadata;
  return (
    <div className="rounded-lg border border-edgeHair bg-surface p-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-ink-mute">
        <span className="rounded border border-edgeHair bg-surface-subtle px-1.5 py-0.5 font-mono font-semibold text-ink-soft">
          #{chunk.fused_rank + 1}
        </span>
        <span className="font-semibold text-ink">{meta.title || meta.doc_id}</span>
        <span className="ml-auto text-ink-mute">Phiên bản v{meta.version}</span>
      </div>
      <div className="mt-1 text-[11px] text-ink-mute">
        {meta.location || meta.heading_path?.join(" > ") || "—"}
      </div>
      <p className="mt-2 whitespace-pre-line break-words text-xs leading-relaxed text-ink-soft">
        {meta.page_content}
      </p>
      <TechnicalDetailsDisclosure className="mt-2 border-t border-edgeHair pt-2">
        <dl className="grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-3">
          <div>
            <dt className="text-ink-mute">Mã tài liệu (doc_id)</dt>
            <dd className="break-all font-mono text-ink">{meta.doc_id}</dd>
          </div>
          <div>
            <dt className="text-ink-mute">Điểm tương đồng (similarity)</dt>
            <dd className="font-mono tabular-nums text-ink">{formatScore(chunk.similarity)}</dd>
          </div>
          <div>
            <dt className="text-ink-mute">Vị trí đoạn (chunk)</dt>
            <dd className="font-mono tabular-nums text-ink">
              {meta.chunk_index + 1}/{meta.chunk_count}
            </dd>
          </div>
        </dl>
      </TechnicalDetailsDisclosure>
    </div>
  );
}

export function KnowledgeQueryPanel({ workspaceId }: { workspaceId: string }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [method, setMethod] = useState<KnowledgeQueryMethod>("hybrid");
  const [task, setTask] = useState<KnowledgeQueryTask>("search");
  const [topK, setTopK] = useState(5);
  const [useThreshold, setUseThreshold] = useState(false);
  const [threshold, setThreshold] = useState(0.65);
  const [prefetch, setPrefetch] = useState(20);
  const [coalesce, setCoalesce] = useState(true);
  const [maxChunks, setMaxChunks] = useState(3);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<KnowledgeQueryResult | null>(null);
  const [elapsedMs, setElapsedMs] = useState<number | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const text = query.trim();
    if (!text) {
      setError("Vui lòng nhập câu hỏi cần kiểm tra.");
      return;
    }
    setLoading(true);
    setError(null);
    setResult(null);
    setElapsedMs(null);
    const startedAt = performance.now();
    try {
      const res = await portalKbService.queryKnowledge(workspaceId, {
        query_text: text,
        top_k: topK,
        method,
        task,
        prefetch_limit: Math.max(prefetch, topK),
        coalesce,
        max_chunks_per_doc: maxChunks,
        ...(useThreshold ? { relevance_threshold: threshold } : {}),
      });
      setResult(res);
      setElapsedMs(performance.now() - startedAt);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Tìm kiếm tri thức thất bại");
    } finally {
      setLoading(false);
    }
  };

  return (
    <section className="rounded-xl border border-edgeHair bg-surface [contain:layout_paint]">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full cursor-pointer items-center gap-2 px-4 py-3 text-left transition-colors hover:bg-surface-subtle/60 bizcare-focus-inset"
      >
        <Search className="h-4 w-4 shrink-0 text-accent-ink" strokeWidth={1.8} aria-hidden="true" />
        <span className="text-sm font-semibold text-ink">Thử hỏi trợ lý</span>
        <span className="hidden text-[11px] text-ink-mute sm:inline">
          Chạy thử tìm kiếm để xem trợ lý AI sẽ lấy đoạn tài liệu nào
        </span>
        <ChevronDown
          className={`ml-auto h-4 w-4 shrink-0 text-ink-mute transition-transform duration-150 ${open ? "rotate-180" : ""}`}
          strokeWidth={2}
          aria-hidden="true"
        />
      </button>

      {open && (
        <div className="border-t border-edgeHair p-4">
          <form onSubmit={handleSubmit} className="space-y-3">
            <div>
              <label htmlFor="kb-query-text" className={LABEL}>
                Câu hỏi cần kiểm tra
              </label>
              <textarea
                id="kb-query-text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                rows={2}
                placeholder="VD: Cửa hàng chính của Mộc Miên ở đâu? Chính sách đổi trả thế nào?"
                className={`${FIELD} resize-y`}
              />
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div>
                <label htmlFor="kb-query-method" className={LABEL}>
                  Chế độ tìm kiếm
                </label>
                <select
                  id="kb-query-method"
                  value={method}
                  onChange={(e) => setMethod(e.target.value as KnowledgeQueryMethod)}
                  className={FIELD}
                >
                  <option value="hybrid">{RETRIEVAL_METHOD_LABELS.hybrid}</option>
                  <option value="dense">{RETRIEVAL_METHOD_LABELS.dense}</option>
                  <option value="sparse">{RETRIEVAL_METHOD_LABELS.sparse}</option>
                </select>
              </div>
              <div>
                <label htmlFor="kb-query-topk" className={LABEL}>
                  Số kết quả tối đa (1–100)
                </label>
                <input
                  id="kb-query-topk"
                  type="number"
                  min={1}
                  max={100}
                  value={topK}
                  onChange={(e) => setTopK(Math.max(1, Math.min(100, Number(e.target.value) || 1)))}
                  className={FIELD}
                />
              </div>
              <div>
                <label htmlFor="kb-query-threshold" className={LABEL}>
                  Ngưỡng độ khớp
                </label>
                <div className="flex items-center gap-2">
                  <input
                    id="kb-query-threshold-enabled"
                    type="checkbox"
                    checked={useThreshold}
                    onChange={(e) => setUseThreshold(e.target.checked)}
                    aria-label="Bật ngưỡng độ khớp tùy chỉnh"
                    className="h-3.5 w-3.5 cursor-pointer accent-[var(--color-accent)]"
                  />
                  <input
                    id="kb-query-threshold"
                    type="number"
                    min={0}
                    max={1}
                    step={0.01}
                    value={threshold}
                    disabled={!useThreshold}
                    onChange={(e) => setThreshold(Math.max(0, Math.min(1, Number(e.target.value) || 0)))}
                    className={`${FIELD} disabled:cursor-not-allowed disabled:opacity-50`}
                  />
                </div>
              </div>
            </div>
            <p className="text-[11px] text-ink-mute">
              Bỏ chọn ngưỡng để dùng mức độ khớp mặc định của doanh nghiệp.
            </p>

            <TechnicalDetailsDisclosure>
              <div className="space-y-3">
                <p className="text-[11px] text-ink-mute">
                  Khi không bật ngưỡng tùy chỉnh, hệ thống dùng khóa cấu hình{" "}
                  <code className="font-mono text-ink">kb_relevance_threshold</code> của doanh nghiệp.
                </p>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div>
                    <label htmlFor="kb-query-prefetch" className={LABEL}>
                      Prefetch limit
                    </label>
                    <input
                      id="kb-query-prefetch"
                      type="number"
                      min={1}
                      max={200}
                      value={prefetch}
                      onChange={(e) => setPrefetch(Math.max(1, Math.min(200, Number(e.target.value) || 1)))}
                      className={FIELD}
                    />
                    <p className="mt-1 text-[10px] text-ink-mute">
                      Tự nâng lên bằng số kết quả tối đa nếu nhỏ hơn.
                    </p>
                  </div>
                  <div>
                    <label htmlFor="kb-query-max-chunks" className={LABEL}>
                      Max chunks / tài liệu
                    </label>
                    <input
                      id="kb-query-max-chunks"
                      type="number"
                      min={1}
                      max={10}
                      value={maxChunks}
                      onChange={(e) => setMaxChunks(Math.max(1, Math.min(10, Number(e.target.value) || 1)))}
                      className={FIELD}
                    />
                  </div>
                  <div>
                    <label htmlFor="kb-query-task" className={LABEL}>
                      Loại tác vụ embedding (task)
                    </label>
                    <select
                      id="kb-query-task"
                      value={task}
                      onChange={(e) => setTask(e.target.value as KnowledgeQueryTask)}
                      className={FIELD}
                    >
                      {KNOWLEDGE_QUERY_TASKS.map((taskKey) => (
                        <option key={taskKey} value={taskKey}>
                          {RETRIEVAL_TASK_LABELS[taskKey]}
                        </option>
                      ))}
                    </select>
                  </div>
                  <label className="flex cursor-pointer items-start gap-2 pt-5 text-[11px] text-ink-soft">
                    <input
                      type="checkbox"
                      checked={coalesce}
                      onChange={(e) => setCoalesce(e.target.checked)}
                      className="mt-0.5 h-3.5 w-3.5 cursor-pointer accent-[var(--color-accent)]"
                    />
                    <span>
                      <span className="block font-semibold text-ink">Gộp đoạn liền kề cùng tài liệu</span>
                      Tránh một tài liệu chiếm hết kết quả.
                    </span>
                  </label>
                </div>
              </div>
            </TechnicalDetailsDisclosure>

            <div className="flex justify-end">
              <Button type="submit" size="sm" disabled={loading || !query.trim()}>
                {loading ? (
                  <span className="inline-flex items-center gap-1.5">
                    <Spinner size="sm" decorative />
                    Đang tìm kiếm...
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1.5">
                    <Search className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
                    Kiểm tra tìm kiếm
                  </span>
                )}
              </Button>
            </div>
          </form>

          {error && (
            <LiveBanner tone="error" className="mt-3">
              {error}
            </LiveBanner>
          )}

          {result && (
            <div className="mt-4 space-y-3">
              <LiveBanner
                tone={result.status === "RETRIEVED" ? "success" : "warning"}
                unstyled
                className="flex flex-wrap items-center gap-2 text-[11px] text-ink-mute"
              >
                {result.status === "RETRIEVED" ? (
                  <Badge variant="success">Đã tìm thấy</Badge>
                ) : (
                  <Badge variant="warning">Không đủ tri thức</Badge>
                )}
                <span>
                  {result.chunks.length} đoạn phù hợp · ngưỡng độ khớp {formatScore(result.relevance_threshold)}
                  {elapsedMs !== null ? ` · ${Math.round(elapsedMs)} ms` : ""}
                </span>
              </LiveBanner>

              {result.chunks.length === 0 ? (
                <div className="rounded-lg border border-edgeHair bg-surface-subtle p-3 text-xs text-ink-soft">
                  Không có đoạn tài liệu nào đạt ngưỡng độ khớp. Hãy thử hạ ngưỡng, đổi sang chế độ
                  tìm kiếm khác, hoặc kiểm tra xem tài liệu đã sẵn sàng chưa.
                </div>
              ) : (
                <div className="space-y-2">
                  {result.chunks.map((chunk) => (
                    <ChunkCard
                      key={`${chunk.chunk_metadata.doc_id}-${chunk.chunk_metadata.chunk_index}-${chunk.fused_rank}`}
                      chunk={chunk}
                    />
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
