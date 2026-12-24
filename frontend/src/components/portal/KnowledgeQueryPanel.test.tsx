import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { portalKbService } from "@/services/portalKbService";
import { KnowledgeQueryPanel } from "./KnowledgeQueryPanel";

describe("KnowledgeQueryPanel", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("folds technical retrieval parameters behind Chi tiết kỹ thuật with aria-expanded", () => {
    render(<KnowledgeQueryPanel workspaceId="ws-1" />);

    const panelToggle = screen.getByRole("button", { name: /Thử hỏi trợ lý/i });
    expect(panelToggle).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(panelToggle);
    expect(panelToggle).toHaveAttribute("aria-expanded", "true");

    const techToggle = screen.getByRole("button", { name: /Chi tiết kỹ thuật/i });
    expect(techToggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByLabelText("Prefetch limit")).not.toBeInTheDocument();

    fireEvent.click(techToggle);
    expect(techToggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByLabelText("Prefetch limit")).toBeInTheDocument();
    expect(screen.getByLabelText("Max chunks / tài liệu")).toBeInTheDocument();

    const thresholdToggle = screen.getByRole("checkbox", {
      name: /Bật ngưỡng độ khớp tùy chỉnh/i,
    });
    expect(thresholdToggle).not.toBeChecked();

    fireEvent.click(techToggle);
    expect(techToggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByLabelText("Prefetch limit")).not.toBeInTheDocument();
  });

  it("hides doc_id, similarity score, and chunk index until Chi tiết kỹ thuật is expanded", async () => {
    vi.spyOn(portalKbService, "queryKnowledge").mockResolvedValue({
      status: "RETRIEVED",
      workspace_id: "ws-1",
      relevance_threshold: 0.45,
      chunks: [
        {
          similarity: 0.876,
          fused_rank: 0,
          chunk_metadata: {
            doc_id: "chinh-sach-doi-tra.pdf",
            title: "Chính sách đổi trả",
            version: 1,
            location: "Mục 1",
            chunk_index: 3,
            chunk_count: 10,
            page_content: "Khách hàng có thể đổi trả trong vòng 7 ngày.",
          },
        },
      ],
    });

    render(<KnowledgeQueryPanel workspaceId="ws-1" />);

    fireEvent.click(screen.getByRole("button", { name: /Thử hỏi trợ lý/i }));
    fireEvent.change(screen.getByPlaceholderText(/VD:/i), {
      target: { value: "đổi trả trong bao lâu" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Kiểm tra tìm kiếm/i }));

    expect(await screen.findByText("Chính sách đổi trả")).toBeInTheDocument();
    expect(screen.getByText(/Khách hàng có thể đổi trả trong vòng 7 ngày/)).toBeInTheDocument();

    // Technical metadata is hidden by default
    expect(screen.queryByText(/chinh-sach-doi-tra\.pdf/)).not.toBeInTheDocument();
    expect(screen.queryByText(/0\.876/)).not.toBeInTheDocument();

    // Expand the chunk's Chi tiết kỹ thuật disclosure (second one on the page after the form disclosure)
    const disclosures = screen.getAllByRole("button", { name: /Chi tiết kỹ thuật/i });
    fireEvent.click(disclosures[disclosures.length - 1]);

    expect(screen.getByText(/chinh-sach-doi-tra\.pdf/)).toBeInTheDocument();
    expect(screen.getByText(/0\.876/)).toBeInTheDocument();
    expect(screen.getByText("4/10")).toBeInTheDocument();
  });

  it("exposes the six embedding task options and sends the selected task in queryKnowledge", async () => {
    const querySpy = vi.spyOn(portalKbService, "queryKnowledge").mockResolvedValue({
      status: "RETRIEVED",
      workspace_id: "ws-1",
      relevance_threshold: 0.45,
      chunks: [],
    });

    render(<KnowledgeQueryPanel workspaceId="ws-1" />);

    fireEvent.click(screen.getByRole("button", { name: /Thử hỏi trợ lý/i }));
    fireEvent.click(screen.getByRole("button", { name: /Chi tiết kỹ thuật/i }));

    const taskSelect = screen.getByLabelText(/Loại tác vụ embedding/i) as HTMLSelectElement;
    expect(taskSelect.value).toBe("search");
    expect(Array.from(taskSelect.options).map((opt) => opt.value)).toEqual([
      "search",
      "qa",
      "factchecking",
      "classification",
      "clustering",
      "similarity",
    ]);

    fireEvent.change(taskSelect, { target: { value: "factchecking" } });
    fireEvent.change(screen.getByPlaceholderText(/VD:/i), {
      target: { value: "Kiểm tra điều kiện bảo hành" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Kiểm tra tìm kiếm/i }));

    expect(await screen.findByText(/Không có đoạn tài liệu nào đạt ngưỡng độ khớp/i)).toBeInTheDocument();
    expect(querySpy).toHaveBeenCalledWith(
      "ws-1",
      expect.objectContaining({
        query_text: "Kiểm tra điều kiện bảo hành",
        task: "factchecking",
      })
    );
  });
});
