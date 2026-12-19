import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MessageBubble } from "./MessageBubble";
import { ChatMessage } from "@/types";

describe("MessageBubble citations UX", () => {
  it("renders clickable link for citations with source_url and internal quote card for citations without URL", () => {
    const message: ChatMessage = {
      id: "msg-1",
      sender: "agent",
      timestamp: "2026-12-18T10:00:00Z",
      text: "Khách được đổi trả trong 7 ngày.\n\nNguồn:\n[1] Chính sách đổi trả (https://shop.example.com/doi-tra)\n[2] Sổ tay nội bộ",
      citations: [
        {
          index: 1,
          doc_id: "policy/returns.md",
          title: "Chính sách đổi trả",
          section: "Điều kiện hoàn tiền",
          quote: "Đổi trả miễn phí trong vòng 7 ngày kể từ khi nhận hàng.",
          source_url: "https://shop.example.com/doi-tra",
        },
        {
          index: 2,
          doc_id: "internal/handbook.md",
          title: "Sổ tay nội bộ",
          section: "Quy trình xử lý",
          quote: "Nhân viên xác nhận tình trạng tem mác trước khi hoàn tiền.",
          source_url: null,
        },
      ],
    };

    render(<MessageBubble message={message} />);

    // Plain-text footer is stripped so citations are not duplicated
    expect(screen.getByText("Khách được đổi trả trong 7 ngày.")).toBeInTheDocument();
    expect(screen.queryByText(/Nguồn:/)).not.toBeInTheDocument();

    // Linked citation opens business URL safely in a new tab
    const link = screen.getByRole("link", { name: /Chính sách đổi trả/i });
    expect(link).toHaveAttribute("href", "https://shop.example.com/doi-tra");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");

    // Unlinked citation is clearly marked as an internal document (not broken/missing)
    expect(screen.getByText("Sổ tay nội bộ")).toBeInTheDocument();
    expect(screen.getByText("Tài liệu nội bộ")).toBeInTheDocument();

    // Clicking "Trích dẫn" reveals the verified verbatim quote
    const quoteButtons = screen.getAllByRole("button", { name: /Trích dẫn/i });
    expect(quoteButtons).toHaveLength(2);
    fireEvent.click(quoteButtons[1]);
    expect(
      screen.getByText(/Nhân viên xác nhận tình trạng tem mác trước khi hoàn tiền\./)
    ).toBeInTheDocument();
  });

  it("blocks unsafe javascript: URLs from rendering as clickable links", () => {
    const message: ChatMessage = {
      id: "msg-2",
      sender: "agent",
      timestamp: "2026-12-18T10:00:00Z",
      text: "Thông tin kiểm tra.",
      citations: [
        {
          index: 1,
          doc_id: "policy/xss.md",
          title: "Tài liệu kiểm thử",
          quote: "Đoạn trích an toàn.",
          source_url: "javascript:alert(1)",
        },
      ],
    };

    render(<MessageBubble message={message} />);
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.getByText("Tài liệu nội bộ")).toBeInTheDocument();
  });
});
