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

  it("handles all 4 (source_url, show_quote) citation matrix combinations", () => {
    const message: ChatMessage = {
      id: "msg-matrix",
      sender: "agent",
      timestamp: "2026-12-19T10:00:00Z",
      text: "Thông tin chính sách tổng hợp.",
      citations: [
        {
          index: 1,
          doc_id: "doc-1.md",
          title: "Case 1 Public + Quote",
          section: "Mục 1",
          quote: "Đoạn trích Case 1.",
          source_url: "https://shop.example.com/case-1",
          show_quote: true,
        },
        {
          index: 2,
          doc_id: "doc-2.md",
          title: "Case 2 Public + No Quote",
          section: "Mục 2",
          quote: "",
          source_url: "https://shop.example.com/case-2",
          show_quote: false,
        },
        {
          index: 3,
          doc_id: "doc-3.md",
          title: "Case 3 Internal + Quote",
          section: "Mục 3",
          quote: "Đoạn trích Case 3.",
          source_url: null,
          show_quote: true,
        },
        {
          index: 4,
          doc_id: "doc-4.md",
          title: "Case 4 Internal + No Quote",
          section: "Mục 4",
          quote: "Không được hiển thị dù còn trong object",
          source_url: null,
          show_quote: false,
        },
      ],
    };

    render(<MessageBubble message={message} />);

    // Cases 1 & 2 render clickable links
    expect(screen.getByRole("link", { name: /Case 1 Public \+ Quote/i })).toHaveAttribute(
      "href",
      "https://shop.example.com/case-1"
    );
    expect(screen.getByRole("link", { name: /Case 2 Public \+ No Quote/i })).toHaveAttribute(
      "href",
      "https://shop.example.com/case-2"
    );

    // Cases 3 & 4 render internal badge and title/section
    expect(screen.getByText("Case 3 Internal + Quote")).toBeInTheDocument();
    expect(screen.getByText("Case 4 Internal + No Quote")).toBeInTheDocument();
    expect(screen.getByText("Mục 4")).toBeInTheDocument();
    expect(screen.getAllByText("Tài liệu nội bộ")).toHaveLength(2);

    // Only Cases 1 & 3 show the "Trích dẫn" toggle button; Cases 2 & 4 hide quote completely
    const quoteButtons = screen.getAllByRole("button", { name: /Trích dẫn/i });
    expect(quoteButtons).toHaveLength(2);
    expect(screen.queryByText(/Không được hiển thị dù còn trong object/)).not.toBeInTheDocument();

    // Expanding both buttons shows only Case 1 and Case 3 quotes
    fireEvent.click(quoteButtons[0]);
    fireEvent.click(quoteButtons[1]);
    expect(screen.getByText(/Đoạn trích Case 1\./)).toBeInTheDocument();
    expect(screen.getByText(/Đoạn trích Case 3\./)).toBeInTheDocument();
  });
});
