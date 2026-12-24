"use client";

import { ChevronDown, Search, SlidersHorizontal } from "lucide-react";
import React, { useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { LiveBanner } from "@/components/ui/LiveBanner";
import { Spinner } from "@/components/ui/Spinner";
import { portalKbService } from "@/services/portalKbService";
import {
  KnowledgeQueryMethod,
  KnowledgeQueryResult,
  RetrievedChunk,
} from "@/types/portal";

const FIELD =
  "w-full rounded-lg border border-edgeHair bg-surface px-3 py-2 text-xs text-ink placeholder:text-ink-mute motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 hover:border-edgeStrong focus-visible:outline-none focus-visible:border-accent focus-visible:ring-2 focus-visible:ring-accent/30";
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
        <span className="font-mono">{meta.doc_id}</span>
        <span className="ml-auto tabular-nums">
          similarity <span className="font-semibold text-ink">{formatScore(chunk.similarity)}</span>
        </span>
      </div>
      <div className="mt-1 text-[11px] text-ink-mute">
        {meta.location || meta.heading_path?.join(" > ") || "—"} · v{meta.version} · chunk{" "}
        {meta.chunk_index + 1}/{meta.chunk_count}
      </div>
      <p className="mt-2 whitespace-pre-line break-words text-xs leading-relaxed text-ink-soft">
        {meta.page_content}
      </p>
    </div>
  );
}

export function KnowledgeQueryPanel({ workspaceId }: { workspaceId: string }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [method, setMethod] = useState<KnowledgeQueryMethod>("hybrid");
  const [topK, setTopK] = useState(5);
  const [useThreshold, setUseThreshold] = useState(false);
  const [threshold, setThreshold] = useState(0.65);
  const [advanced, setAdvanced] = useState(false);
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
      setError("Vui lòng nhập câu hỏi cần truy xuất.");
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
        prefetch_limit: Math.max(prefetch, topK),
        coalesce,
        max_chunks_per_doc: maxChunks,
        ...(useThreshold ? { relevance_threshold: threshold } : {}),
      });
      setResult(res);
      setElapsedMs(performance.now() - startedAt);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Truy xuất tri thức thất bại");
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
        className="flex w-full cursor-pointer items-center gap-2 px-4 py-3 text-left transition-colors hover:bg-surface-subtle/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent/40"
      >
        <Search className="h-4 w-4 shrink-0 text-accent-ink" strokeWidth={1.8} aria-hidden="true" />
        <span className="text-sm font-semibold text-ink">Kiểm thử truy xuất</span>
        <span className="hidden text-[11px] text-ink-mute sm:inline">
          Chạy thử Retrieval để xem AI sẽ lấy đoạn tài liệu nào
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
                Câu hỏi / truy vấn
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
                  Phương thức
                </label>
                <select
                  id="kb-query-method"
                  value={method}
                  onChange={(e) => setMethod(e.target.value as KnowledgeQueryMethod)}
                  className={FIELD}
                >
                  <option value="hybrid">Hybrid (dense + BM25)</option>
                  <option value="dense">Dense (ngữ nghĩa)</option>
                  <option value="sparse">Sparse (BM25)</option>
                </select>
              </div>
              <div>
                <label htmlFor="kb-query-topk" className={LABEL}>
                  Top K (1–100)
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
                  Ngưỡng relevance
                </label>
                <div className="flex items-center gap-2">
                  <input
                    id="kb-query-threshold-enabled"
                    type="checkbox"
                    checked={useThreshold}
                    onChange={(e) => setUseThreshold(e.target.checked)}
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
              Bỏ trống ngưỡng để dùng cấu hình `kb_relevance_threshold` của workspace.
            </p>

            <button
              type="button"
              onClick={() => setAdvanced((v) => !v)}
              className="inline-flex cursor-pointer items-center gap-1.5 text-[11px] font-semibold text-accent-ink hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40"
            >
              <SlidersHorizontal className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
              Tuỳ chọn nâng cao
              <ChevronDown
                className={`h-3 w-3 transition-transform duration-150 ${advanced ? "rotate-180" : ""}`}
                strokeWidth={2}
                aria-hidden="true"
              />
            </button>

            {advanced && (
              <div className="grid grid-cols-1 gap-3 rounded-lg border border-edgeHair bg-surface-subtle p-3 sm:grid-cols-3">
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
                    Tự nâng lên bằng Top K nếu nhỏ hơn.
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
                <label className="flex cursor-pointer items-start gap-2 pt-1 text-[11px] text-ink-soft">
                  <input
                    type="checkbox"
                    checked={coalesce}
                    onChange={(e) => setCoalesce(e.target.checked)}
                    className="mt-0.5 h-3.5 w-3.5 cursor-pointer accent-[var(--color-accent)]"
                  />
                  <span>
                    <span className="block font-semibold text-ink">Gộp chunk cùng tài liệu</span>
                    Tránh một tài liệu chiếm hết kết quả.
                  </span>
                </label>
              </div>
            )}

            <div className="flex justify-end">
              <Button type="submit" size="sm" disabled={loading || !query.trim()}>
                {loading ? (
                  <span className="inline-flex items-center gap-1.5">
                    <Spinner size="sm" decorative />
                    Đang truy xuất...
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1.5">
                    <Search className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
                    Truy xuất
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
                  {result.chunks.length} đoạn · ngưỡng {formatScore(result.relevance_threshold)}
                  {elapsedMs !== null ? ` · ${Math.round(elapsedMs)} ms` : ""}
                </span>
              </LiveBanner>

              {result.chunks.length === 0 ? (
                <div className="rounded-lg border border-edgeHair bg-surface-subtle p-3 text-xs text-ink-soft">
                  Không có đoạn nào vượt ngưỡng relevance. Thử hạ ngưỡng, đổi phương thức
                  sang <span className="font-mono">dense</span>/<span className="font-mono">sparse</span>,
                  hoặc kiểm tra tài liệu đã được index chưa.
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
