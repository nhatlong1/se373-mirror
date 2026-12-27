import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { RunStatus, TraceRunDetail as Detail } from "@/types/portalConfig";
import { JsonBlock, TraceRunDetail } from "./TraceRunDetail";

const detail: Detail = {
  summary: {
    run_id: "run-1",
    conversation_id: "conv-1",
    channel: "widget",
    timestamp: "2026-01-01T00:00:00+00:00",
    handler: "uc02",
    use_cases: ["UC-01", "UC-02", "UC-08"],
    intent: "faq",
    status: "success",
    latency_ms: 1200,
    total_tokens: 100,
    estimated_cost_usd: 0.001,
    tool_calls_count: 0,
    uc08_verdict: "revise",
    staff_review: null,
    input_preview: "Giờ mở cửa?",
    reply_preview: "Dạ 8h ạ.",
  },
  workspace_id: "moc-mien-florist",
  nodes: [{ node: "uc08_review", latency_ms: 12, status: "success", scope: "workflow" }],
  classification: null,
  retrieval: null,
  tool_calls: [],
  skills: [],
  reviewer: {
    rounds: [
      {
        round_index: 0,
        draft: "Bản nháp sai",
        review: {
          verdict: "revise",
          findings: [
            { rule: "grounded", severity: "high", span: "8h", message: "Sai giờ", suggestion: "Dùng 9h" },
          ],
        },
        revised_draft: "Bản đã sửa",
        reviewer_latency_ms: 10,
      },
    ],
  },
  review: { uc08_verdict: "revise", staff_status: null, staff_reason: null, review_id: null },
  tokens: {
    total_tokens: 100,
    prompt_tokens: 60,
    completion_tokens: 40,
    estimated_cost_usd: 0.001,
    sources: [],
  },
  memory: null,
  compaction: null,
  ticket_branch: [],
  money_guard: null,
  confirmations: [],
  errors: [],
  input_message: "Giờ mở cửa?",
  final_response: "Dạ 9h ạ.",
  raw: [],
};

describe("TraceRunDetail", () => {
  it("renders the reviewer coordination rounds (draft, findings, revised, verdict)", () => {
    render(<TraceRunDetail detail={detail} />);

    expect(screen.getByText(/Vòng 0: Cần chỉnh sửa/)).toBeInTheDocument();
    expect(screen.getByText(/Bản nháp sai/)).toBeInTheDocument();
    expect(screen.getByText(/Căn cứ/)).toBeInTheDocument();
    expect(screen.getByText(/Bản đã sửa/)).toBeInTheDocument();
    expect(screen.queryByText(/UC-\d/)).not.toBeInTheDocument();
  });
});

describe("TraceRunDetail — chi tiết từng bước (Portal > Tiến trình)", () => {
  const stepDetail: Detail = {
    ...detail,
    summary: { ...detail.summary, flags: ["staff_review", "tool_failed"] },
    nodes: [
      {
        node: "classify",
        latency_ms: 30,
        status: "success",
        scope: "workflow",
        summary: { input: { message: "Hoa bị dập" }, output: { primary_intent: "complaint", sentiment: "negative" } },
      },
      {
        node: "check_review",
        latency_ms: 2,
        status: "success",
        scope: "workflow",
        summary: { output: { needs_staff_review: true, reason: "Khiếu nại cần nhân viên xử lý" } },
      },
    ],
    routing: [
      { after: "classify", route: "uc03", reason: "Ý định chính 'complaint' cần tra cứu hệ thống của tiệm" },
      { after: "check_review", route: "open_review", reason: "Cần nhân viên duyệt: Khiếu nại cần nhân viên xử lý" },
    ],
    retrieval: {
      query: "giờ mở cửa",
      documents: [
        {
          doc_id: "gio.md",
          title: "Giờ mở cửa",
          section: "Chi nhánh",
          dense_score: 0.81,
          fused_rank: 0,
          chunk_index: 2,
          source_url: "https://example.com/gio",
          show_quote: false,
        },
      ],
      citations: [],
    },
    tool_calls: [
      { tool_name: "get_order", arguments: {}, output: { status: "api_unavailable", attempts: 3 }, latency_ms: 40, status: "success" },
    ],
    reviewer: { ...detail.reviewer, final_reply: "Câu sau kiểm duyệt" },
  };

  it("shows the warnings banner and badges for flagged runs", () => {
    render(<TraceRunDetail detail={stepDetail} />);
    expect(screen.getByText("Cần chú ý:")).toBeInTheDocument();
    expect(screen.getByText("Chuyển nhân viên duyệt")).toBeInTheDocument();
    expect(screen.getByText("Công cụ trả lỗi")).toBeInTheDocument();
  });

  it("opens steps that need attention and explains the branch taken", () => {
    render(<TraceRunDetail detail={stepDetail} />);
    // check_review needs staff review -> open by default, with its reason and branch
    expect(screen.getByText("Cần nhân viên duyệt")).toBeInTheDocument();
    expect(screen.getByText(/→ Rẽ sang: Chuyển nhân viên duyệt/)).toBeInTheDocument();
    // classify is fine -> collapsed until clicked
    expect(screen.queryByText("Hoa bị dập")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Phân loại ý định/ }));
    expect(screen.getByText("Hoa bị dập")).toBeInTheDocument();
    expect(screen.getByText(/→ Rẽ sang: Tra cứu & tạo ticket/)).toBeInTheDocument();
  });

  it("shows RAG query, rank, similarity, quote setting and source link", () => {
    render(<TraceRunDetail detail={stepDetail} />);
    expect(screen.getByText("giờ mở cửa")).toBeInTheDocument();
    expect(screen.getByText("#1")).toBeInTheDocument();
    expect(screen.getByText("0.81")).toBeInTheDocument();
    expect(screen.getByText("Độ tương đồng")).toBeInTheDocument();
    expect(screen.queryByText("Cosine")).not.toBeInTheDocument();
    expect(screen.getByText("ẩn")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Giờ mở cửa" })).toHaveAttribute("href", "https://example.com/gio");
  });

  it("highlights a failing tool with Vietnamese status and folds raw status and JSON behind Chi tiết kỹ thuật", () => {
    render(<TraceRunDetail detail={stepDetail} />);
    expect(screen.getByText("Hệ thống tạm gián đoạn")).toBeInTheDocument();
    expect(screen.getByText("gọi lại 2 lần")).toBeInTheDocument();
    expect(screen.queryByText("api_unavailable")).not.toBeInTheDocument();

    const techToggle = screen.getByRole("button", { name: /Chi tiết kỹ thuật/i });
    fireEvent.click(techToggle);
    expect(screen.getByText("api_unavailable")).toBeInTheDocument();
  });

  it("compares the draft before and after the reviewer", () => {
    render(<TraceRunDetail detail={stepDetail} />);
    expect(screen.getByText("Trước kiểm duyệt")).toBeInTheDocument();
    expect(screen.getByText("Câu sau kiểm duyệt")).toBeInTheDocument();
  });

  it("exposes accessible captions and scope=\"col\" on every table header", () => {
    const { container } = render(<TraceRunDetail detail={stepDetail} />);
    const tables = container.querySelectorAll("table");
    expect(tables).toHaveLength(2);
    tables.forEach((table) => {
      const caption = table.querySelector("caption");
      expect(caption).toBeInTheDocument();
      expect(caption?.textContent?.trim().length).toBeGreaterThan(0);
      const headers = table.querySelectorAll("th");
      expect(headers.length).toBeGreaterThan(0);
      headers.forEach((th) => {
        expect(th).toHaveAttribute("scope", "col");
      });
    });
  });

  it("sets type='button' and toggles aria-expanded on raw trace data and JsonBlock disclosures", () => {
    render(<TraceRunDetail detail={{ ...detail, raw: [{ event: "start" }] }} />);

    const rawToggle = screen.getByRole("button", { name: /Xem 1 dòng dữ liệu gốc/i });
    expect(rawToggle).toHaveAttribute("type", "button");
    expect(rawToggle).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(rawToggle);
    expect(rawToggle).toHaveAttribute("aria-expanded", "true");

    fireEvent.click(rawToggle);
    expect(rawToggle).toHaveAttribute("aria-expanded", "false");
  });

  it("sets type='button' and toggles aria-expanded in JsonBlock when content exceeds max", () => {
    render(<JsonBlock value={"x".repeat(700)} max={100} />);

    const toggle = screen.getByRole("button", { name: "Xem đầy đủ" });
    expect(toggle).toHaveAttribute("type", "button");
    expect(toggle).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(toggle).toHaveTextContent("Thu gọn");

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
  });

  it("renders a dedicated Messenger deliveries section with status, kind, mapped reason, detail, and message IDs", () => {
    const detailWithDeliveries: Detail = {
      ...detail,
      summary: { ...detail.summary, channel: "messenger", delivery: "blocked" },
      deliveries: [
        {
          timestamp: "2026-01-12T10:05:00Z",
          kind: "reply",
          status: "sent",
          reason: null,
          detail: "Đã gửi thành công qua Graph API",
          message_ids: ["m_123456", "m_789012"],
        },
        {
          timestamp: "2026-01-12T10:10:00Z",
          kind: "review_reply",
          status: "blocked",
          reason: "OUTSIDE_24H_WINDOW",
          detail: "Khách đã nhắn quá 24 giờ nên Messenger chặn gửi.",
          message_ids: [],
        },
        {
          timestamp: "2026-01-12T10:15:00Z",
          kind: "ticket_update",
          status: "failed",
          reason: "NO_CONVERSATION",
          detail: "Không tìm thấy hội thoại khách hàng",
        },
      ],
    };

    render(<TraceRunDetail detail={detailWithDeliveries} />);

    expect(screen.getByText("Gửi qua Messenger")).toBeInTheDocument();
    expect(screen.getByText("Đã gửi")).toBeInTheDocument();
    expect(screen.getByText("Trả lời tự động")).toBeInTheDocument();
    expect(screen.getByText("Đã gửi thành công qua Graph API")).toBeInTheDocument();
    expect(screen.getByText("m_123456")).toBeInTheDocument();
    expect(screen.getByText("m_789012")).toBeInTheDocument();

    expect(screen.getByText("Bị chặn")).toBeInTheDocument();
    expect(screen.getByText("Trả lời sau duyệt")).toBeInTheDocument();
    expect(screen.getByText("Ngoài 24 giờ")).toBeInTheDocument();
    expect(screen.getByText("Khách đã nhắn quá 24 giờ nên Messenger chặn gửi.")).toBeInTheDocument();

    expect(screen.getByText("Gửi lỗi")).toBeInTheDocument();
    expect(screen.getByText("Cập nhật ticket")).toBeInTheDocument();
    expect(screen.getByText("Không có hội thoại")).toBeInTheDocument();
    expect(screen.getByText("Không tìm thấy hội thoại khách hàng")).toBeInTheDocument();
  });

  it("omits the Messenger deliveries section when deliveries is empty or undefined", () => {
    render(<TraceRunDetail detail={{ ...detail, deliveries: [] }} />);
    expect(screen.queryByText("Gửi qua Messenger")).not.toBeInTheDocument();
  });
});

describe("TraceRunDetail — observability parity", () => {
  it.each<[RunStatus, string, string]>([
    ["success", "Thành công", "text-status-success"],
    ["error", "Lỗi", "text-status-urgent"],
    ["flagged", "Cần kiểm tra", "text-status-high"],
    ["degraded", "Suy giảm", "text-status-high"],
    ["pending_review", "Chờ nhân viên duyệt", "text-status-high"],
  ])("renders %s run status in the header with label %s and tone class %s", (status, expectedLabel, expectedToneClass) => {
    const { container } = render(
      <TraceRunDetail
        detail={{
          ...detail,
          summary: { ...detail.summary, status },
        }}
      />
    );

    const header = container.querySelector("header");
    expect(header).not.toBeNull();
    const pill = header?.querySelector("span.inline-flex");
    expect(pill).toHaveTextContent(expectedLabel);
    expect(pill?.className).toContain(expectedToneClass);
    if (status === "flagged" || status === "degraded") {
      expect(header).not.toHaveTextContent("Chờ nhân viên duyệt");
    }
  });

  it("treats sent tool calls as successful with 'Đã gửi' badge and does not mark parent step as failed", () => {
    const sentDetail: Detail = {
      ...detail,
      nodes: [
        {
          node: "deliver",
          latency_ms: 85,
          status: "success",
          scope: "workflow",
          summary: { output: { tool_statuses: ["sent"] } },
        },
      ],
      tool_calls: [
        {
          tool_name: "send_message",
          arguments: { recipient_id: "psid-1", kind: "reply" },
          output: { status: "sent", message_ids: ["m_1"] },
          latency_ms: 80,
          status: "success",
        },
      ],
    };

    const { container } = render(<TraceRunDetail detail={sentDetail} />);

    // Tool card shows green "Đã gửi" badge and stays collapsed by default
    const sentPill = screen.getByText("Đã gửi");
    expect(sentPill.className).toContain("text-status-success");
    expect(sentPill.className).not.toContain("text-status-urgent");

    const toolButton = sentPill.closest("button");
    expect(toolButton).toHaveAttribute("aria-expanded", "false");

    // Parent step "Gửi câu trả lời" does not get fail/warn styling
    const stepButton = screen.getByRole("button", { name: /Gửi câu trả lời/ });
    const stepItem = stepButton.closest("li");
    expect(stepItem?.className).not.toContain("border-status-urgent");
    expect(stepItem?.className).not.toContain("border-status-high");
    expect(container.querySelector("li")?.textContent).not.toContain("Lỗi");
  });

  it("renders embedding cost row without altering backend totals and warns about every unpriced model", () => {
    const costDetail: Detail = {
      ...detail,
      tokens: {
        total_tokens: 450,
        prompt_tokens: 350,
        completion_tokens: 100,
        estimated_cost_usd: 0.0025,
        sources: [
          {
            source: "workflow",
            prompt_tokens: 230,
            completion_tokens: 100,
            total_tokens: 330,
            estimated_cost_usd: 0.0021,
            llm_calls: 2,
          },
        ],
        embedding_tokens: 120,
        embedding_cost_usd: 0.0004,
        has_unpriced_model: true,
        unpriced_models: ["custom-llm-v2", "custom-embed-v1"],
      },
      embedding_calls: [
        {
          operation: "embed_query",
          batch_size: 1,
          latency_ms: 24.4,
          status: "success",
          model_name: "custom-embed-v1",
          prompt_tokens: 120,
          total_tokens: 120,
          estimated_cost_usd: 0.0004,
          unpriced_model: true,
        },
      ],
    };

    render(<TraceRunDetail detail={costDetail} />);

    // Unpriced model warning banner lists every unpriced model
    const warning = screen.getByRole("status");
    expect(warning).toHaveTextContent("custom-llm-v2");
    expect(warning).toHaveTextContent("custom-embed-v1");

    // Embedding row appears in cost table
    expect(screen.getByText(/^Embedding/)).toBeInTheDocument();
    expect(screen.getByText("$0.00040")).toBeInTheDocument();

    // Backend total row remains untouched
    const totalRow = screen.getByText("Cả lượt").closest("tr");
    expect(totalRow).toHaveTextContent("350");
    expect(totalRow).toHaveTextContent("100");
    expect(totalRow).toHaveTextContent("450");
    expect(totalRow).toHaveTextContent("$0.00250");
  });

  it("renders workflow fast_path badge with kind and skipped steps", () => {
    render(
      <TraceRunDetail
        detail={{
          ...detail,
          fast_path: { kind: "chitchat", skipped: ["uc03", "uc08_review"] },
        }}
      />
    );

    expect(
      screen.getByText(/Trả lời nhanh: Trò chuyện chung · bỏ qua Tra cứu & tạo ticket, Kiểm tra bản nháp/)
    ).toBeInTheDocument();
  });

  it("renders UC-03 fast_path badge with tool, intent, and confidence", () => {
    render(
      <TraceRunDetail
        detail={{
          ...detail,
          fast_path: { used: true, tool: "get_order", intent: "order_status", confidence: 0.96 },
        }}
      />
    );

    expect(screen.getByText(/Trả lời nhanh: Tra cứu đơn hàng · 96%/)).toBeInTheDocument();
  });

  it("omits fast_path badge when fast_path is unused or absent", () => {
    const { rerender } = render(<TraceRunDetail detail={{ ...detail, fast_path: null }} />);
    expect(screen.queryByText(/Trả lời nhanh:/)).not.toBeInTheDocument();

    rerender(<TraceRunDetail detail={{ ...detail, fast_path: { used: false } }} />);
    expect(screen.queryByText(/Trả lời nhanh:/)).not.toBeInTheDocument();
  });

  it("renders llm_errors prominently and folds llm_calls and embedding_calls tables behind TechnicalDetailsDisclosure with accessible headers", () => {
    const diagDetail: Detail = {
      ...detail,
      llm_errors: [
        {
          model_name: "gpt-4o-mini",
          latency_ms: 1540.7,
          status: "error",
          error: "APITimeoutError: request timed out after 1.5s",
        },
      ],
      llm_calls: [
        {
          model_name: "gpt-4o-mini",
          latency_ms: 412.2,
          prompt_tokens: 180,
          completion_tokens: 65,
          total_tokens: 245,
          status: "success",
        },
        {
          model_name: "custom-model-x",
          latency_ms: 210,
          prompt_tokens: 50,
          completion_tokens: 10,
          total_tokens: 60,
          status: "success",
          unpriced_model: true,
        },
      ],
      embedding_calls: [
        {
          operation: "embed_query",
          batch_size: 1,
          latency_ms: 33.6,
          status: "error",
          model_name: "text-embedding-3-small",
          prompt_tokens: 42,
          total_tokens: 42,
          estimated_cost_usd: 0.00001,
          error: "ConnectionError: embedding endpoint unreachable",
        },
      ],
    };

    const { container } = render(<TraceRunDetail detail={diagDetail} />);

    // llm_errors are visible immediately without opening disclosure
    const errorNotice = screen.getByRole("alert");
    expect(errorNotice).toHaveTextContent("gpt-4o-mini");
    expect(errorNotice).toHaveTextContent("1.541 ms");
    expect(errorNotice).toHaveTextContent("APITimeoutError: request timed out after 1.5s");

    // Per-call tables are collapsed by default
    expect(screen.queryByText("Các lượt gọi LLM (2)")).not.toBeInTheDocument();
    expect(screen.queryByText("Các lượt gọi Embedding (1)")).not.toBeInTheDocument();

    // Expand TechnicalDetailsDisclosure
    const disclosureButton = screen.getByRole("button", {
      name: /Chi tiết kỹ thuật \(2 lượt gọi LLM, 1 lượt gọi embedding\)/i,
    });
    expect(disclosureButton).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(disclosureButton);
    expect(disclosureButton).toHaveAttribute("aria-expanded", "true");

    // Verify per-call LLM and embedding rows
    expect(screen.getByText("Các lượt gọi LLM (2)")).toBeInTheDocument();
    expect(screen.getByText("custom-model-x")).toBeInTheDocument();
    expect(screen.getByText("412 ms")).toBeInTheDocument();

    expect(screen.getByText("Các lượt gọi Embedding (1)")).toBeInTheDocument();
    expect(screen.getByText("text-embedding-3-small")).toBeInTheDocument();
    expect(screen.getByText("embed_query")).toBeInTheDocument();
    expect(screen.getByText("ConnectionError: embedding endpoint unreachable")).toBeInTheDocument();

    // Verify every table (including newly revealed LLM and embedding tables) has caption + scope="col"
    const tables = container.querySelectorAll("table");
    expect(tables).toHaveLength(3); // cost table + llm_calls table + embedding_calls table
    tables.forEach((table) => {
      const caption = table.querySelector("caption");
      expect(caption).toBeInTheDocument();
      expect(caption?.textContent?.trim().length).toBeGreaterThan(0);
      const headers = table.querySelectorAll("th");
      expect(headers.length).toBeGreaterThan(0);
      headers.forEach((th) => {
        expect(th).toHaveAttribute("scope", "col");
      });
    });
  });

  it("omits diagnostic sections cleanly for legacy trace payloads without new fields", () => {
    render(<TraceRunDetail detail={detail} />);
    expect(screen.queryByText("Chẩn đoán LLM & Embedding")).not.toBeInTheDocument();
    expect(screen.queryByText(/^Embedding/)).not.toBeInTheDocument();
    expect(screen.queryByText(/thiếu bảng giá/)).not.toBeInTheDocument();
  });

  it("renders copyable langfuse_trace_id and external Langfuse link when langfuse_url is present", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const lfId = "0123456789abcdef0123456789abcdef"; // pragma: allowlist secret
    const lfUrl = `https://cloud.langfuse.com/project/proj-1/traces/${lfId}`;
    const detailWithLangfuse: Detail = {
      ...detail,
      langfuse_trace_id: lfId,
      langfuse_url: lfUrl,
      summary: {
        ...detail.summary,
        langfuse_trace_id: lfId,
        langfuse_url: lfUrl,
      },
    };

    render(<TraceRunDetail detail={detailWithLangfuse} />);

    expect(screen.getByText("Langfuse Trace ID:")).toBeInTheDocument();
    expect(screen.getByText(lfId)).toBeInTheDocument();

    const copyButton = screen.getByRole("button", { name: "Sao chép Langfuse Trace ID" });
    expect(copyButton).toHaveAttribute("type", "button");
    fireEvent.click(copyButton);
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith(lfId);
      expect(screen.getByText("Đã sao chép")).toBeInTheDocument();
    });

    const link = screen.getByRole("link", { name: /Mở trên Langfuse/i });
    expect(link).toHaveAttribute("href", lfUrl);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("hides external Langfuse link when langfuse_url is null or unsafe and preserves layout when absent", () => {
    const lfId = "abcdef0123456789abcdef0123456789"; // pragma: allowlist secret

    const { rerender } = render(
      <TraceRunDetail
        detail={{
          ...detail,
          langfuse_trace_id: lfId,
          langfuse_url: null,
        }}
      />
    );
    expect(screen.getByText(lfId)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Mở trên Langfuse/i })).not.toBeInTheDocument();

    rerender(
      <TraceRunDetail
        detail={{
          ...detail,
          langfuse_trace_id: lfId,
          langfuse_url: "javascript:alert(1)",
        }}
      />
    );
    expect(screen.getByText(lfId)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Mở trên Langfuse/i })).not.toBeInTheDocument();

    rerender(<TraceRunDetail detail={detail} />);
    expect(screen.queryByText("Langfuse Trace ID:")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Mở trên Langfuse/i })).not.toBeInTheDocument();
  });

  it("renders UC-02 tool labels, amber skipped pills, and diagnostic metadata inside Chi tiết kỹ thuật", () => {
    const uc02Detail: Detail = {
      ...detail,
      tool_calls: [
        {
          tool_name: "search_kb",
          arguments: { query: "chính sách đổi trả" },
          output: { hits: 4 },
          latency_ms: 142,
          status: "success",
        },
        {
          tool_name: "read_chunks",
          arguments: { chunk_ids: ["chk_8821", "chk_8824"] },
          output: { skipped: true, message: "Quota exhausted for read_chunks" },
          latency_ms: 1,
          status: "skipped",
          metadata: {
            budget_skipped: true,
            unproductive: true,
            reason: "read_chunks_quota_exhausted",
          },
        },
        {
          tool_name: "list_documents",
          arguments: { query: "bảo hành" },
          output: { skipped: true },
          latency_ms: 2,
          status: "SKIPPED",
          metadata: {},
        },
        {
          tool_name: "query_table",
          arguments: { table: "pricing" },
          output: { rows: 3 },
          latency_ms: 38,
          status: "success",
        },
        {
          tool_name: "submit_answer",
          arguments: { citations: ["doc-1"] },
          output: { accepted: true },
          latency_ms: 12,
          status: "success",
        },
      ],
    };

    render(<TraceRunDetail detail={uc02Detail} />);

    expect(screen.getByText("Tìm kho tri thức")).toBeInTheDocument();
    expect(screen.getByText("Đọc đoạn tài liệu")).toBeInTheDocument();
    expect(screen.getByText("Liệt kê tài liệu")).toBeInTheDocument();
    expect(screen.getByText("Tra cứu bảng dữ liệu")).toBeInTheDocument();
    expect(screen.getByText("Gửi câu trả lời có trích dẫn")).toBeInTheDocument();

    const skippedPills = screen.getAllByText("Bỏ qua");
    expect(skippedPills).toHaveLength(2);
    skippedPills.forEach((pill) => {
      expect(pill.className).toContain("text-status-high");
      expect(pill.className).not.toContain("text-status-success");
      expect(pill.className).not.toContain("text-status-urgent");
    });

    // Skipped card stays collapsed by default, then reveals metadata under Chi tiết kỹ thuật
    const readChunksBtn = screen.getByRole("button", { name: /Đọc đoạn tài liệu/ });
    expect(readChunksBtn).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(readChunksBtn);
    expect(readChunksBtn).toHaveAttribute("aria-expanded", "true");

    const techToggle = screen.getByRole("button", { name: /Chi tiết kỹ thuật/i });
    fireEvent.click(techToggle);
    expect(screen.getByText("Siêu dữ liệu chẩn đoán")).toBeInTheDocument();
    expect(screen.getByText(/read_chunks_quota_exhausted/)).toBeInTheDocument();
    expect(screen.getByText(/budget_skipped/)).toBeInTheDocument();

    // Collapse read_chunks and open list_documents (empty metadata `{}`) -> omits metadata heading
    fireEvent.click(readChunksBtn);
    const listDocsBtn = screen.getByRole("button", { name: /Liệt kê tài liệu/ });
    fireEvent.click(listDocsBtn);
    fireEvent.click(screen.getByRole("button", { name: /Chi tiết kỹ thuật/i }));
    expect(screen.queryByText("Siêu dữ liệu chẩn đoán")).not.toBeInTheDocument();

    // Collapse list_documents and open search_kb (undefined metadata) -> omits metadata heading
    fireEvent.click(listDocsBtn);
    const searchKbBtn = screen.getByRole("button", { name: /Tìm kho tri thức/ });
    fireEvent.click(searchKbBtn);
    fireEvent.click(screen.getByRole("button", { name: /Chi tiết kỹ thuật/i }));
    expect(screen.queryByText("Siêu dữ liệu chẩn đoán")).not.toBeInTheDocument();
  });

  it("renders a visible compaction summary when compaction succeeds and keeps raw JSON in technical details", () => {
    const compactedDetail: Detail = {
      ...detail,
      memory: { history_turns: 20 },
      compaction: {
        compacted: true,
        turn: 12,
        messages_before: 24,
        messages_after: 8,
        latency_ms: 356.7,
        summary: "Khách đã xác minh đơn #DH-8821 và hỏi giờ giao hàng.",
      },
    };

    render(<TraceRunDetail detail={compactedDetail} />);

    expect(screen.getByText("Bộ nhớ, ticket, xác nhận")).toBeInTheDocument();
    expect(screen.getByText("Đã nén ngữ cảnh")).toBeInTheDocument();
    expect(screen.getByText(/24 → 8 tin nhắn/)).toBeInTheDocument();
    expect(screen.getByText(/Lượt 12/)).toBeInTheDocument();
    expect(screen.getByText(/Độ trễ: 357 ms/)).toBeInTheDocument();
    expect(
      screen.getByText(/Khách đã xác minh đơn #DH-8821 và hỏi giờ giao hàng\./)
    ).toBeInTheDocument();

    // Raw compaction JSON stays collapsed until Chi tiết kỹ thuật is expanded
    expect(screen.queryByText("Tóm tắt ngữ cảnh")).not.toBeInTheDocument();
    const techToggle = screen.getByRole("button", { name: /Chi tiết kỹ thuật/i });
    fireEvent.click(techToggle);
    expect(screen.getByText("Tóm tắt ngữ cảnh")).toBeInTheDocument();
    expect(screen.getByText(/"messages_after": 8/)).toBeInTheDocument();
  });

  it("renders an inline warning notice for rejected compaction on degraded runs", () => {
    const rejectedDetail: Detail = {
      ...detail,
      summary: { ...detail.summary, status: "degraded" },
      memory: { history_turns: 24 },
      compaction: {
        compacted: false,
        rejected: "Tóm tắt bỏ sót thông tin đơn hàng đã xác minh (#DH-8821). Giữ nguyên toàn bộ lịch sử hội thoại.",
        messages_before: 24,
        latency_ms: 412,
      },
    };

    render(<TraceRunDetail detail={rejectedDetail} />);

    expect(screen.getByText("Suy giảm")).toBeInTheDocument();
    expect(screen.getByText("Từ chối nén ngữ cảnh")).toBeInTheDocument();
    expect(screen.getByText(/24 tin nhắn trước · Độ trễ: 412 ms/)).toBeInTheDocument();
    expect(
      screen.getByText(
        /Tóm tắt bỏ sót thông tin đơn hàng đã xác minh \(#DH-8821\)\. Giữ nguyên toàn bộ lịch sử hội thoại\./
      )
    ).toBeInTheDocument();
    expect(screen.queryByText("Tóm tắt ngữ cảnh")).not.toBeInTheDocument();
  });

  it("renders a neutral status pill for partial or legacy compaction payloads without NaN or runtime errors", () => {
    const { container, rerender } = render(
      <TraceRunDetail
        detail={{
          ...detail,
          compaction: {
            turn: Number.NaN,
            messages_before: null,
            messages_after: undefined,
            latency_ms: Number.NaN,
          },
        }}
      />
    );

    expect(screen.getByText("Chưa nén ngữ cảnh")).toBeInTheDocument();
    expect(container.textContent).not.toContain("NaN");

    rerender(
      <TraceRunDetail
        detail={{
          ...detail,
          compaction: {},
        }}
      />
    );
    expect(screen.getByText("Chưa nén ngữ cảnh")).toBeInTheDocument();
    expect(container.textContent).not.toContain("NaN");
  });
});
