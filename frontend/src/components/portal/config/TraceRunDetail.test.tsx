import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { TraceRunDetail as Detail } from "@/types/portalConfig";
import { TraceRunDetail } from "./TraceRunDetail";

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
