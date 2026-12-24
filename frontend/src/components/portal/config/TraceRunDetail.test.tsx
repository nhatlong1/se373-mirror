import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { TraceRunDetail as Detail } from "@/types/portalConfig";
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
