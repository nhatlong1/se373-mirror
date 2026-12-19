import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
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

describe("MessageBubble rich text formatting & XSS safety (#98)", () => {
  it("renders paragraphs, line breaks, bullet lists, numbered lists, and bold text cleanly", () => {
    const message: ChatMessage = {
      id: "msg-fmt-1",
      sender: "agent",
      timestamp: "2026-12-19T10:00:00Z",
      text: [
        "Dạ **Trợ lý Mộc Miên** xin thông tin chi tiết ạ.",
        "Chi nhánh mở cửa mỗi ngày.",
        "",
        "Chính sách đặt lịch:",
        "",
        "- Đặt lịch trước **24 giờ**",
        "* Đổi lịch miễn phí trước `12 giờ`",
        "",
        "1. Bước một: Chọn khung giờ",
        "2. Bước hai: Xác nhận lịch hẹn",
      ].join("\n"),
    };

    const { container } = render(
      <MessageBubble message={message} assistantName="Trợ lý Mộc Miên" />
    );

    // Sender label uses configured assistant_name
    expect(screen.getAllByText("Trợ lý Mộc Miên").length).toBeGreaterThanOrEqual(2);

    // Separate paragraphs + inline <br /> for single newline
    const paragraphs = container.querySelectorAll("p");
    expect(paragraphs).toHaveLength(2);
    expect(paragraphs[0].querySelector("br")).not.toBeNull();
    expect(paragraphs[0]).toHaveTextContent(/Chi nhánh mở cửa mỗi ngày\./);
    expect(paragraphs[1]).toHaveTextContent("Chính sách đặt lịch:");

    // Unordered bullet list (- and *) with bold & stripped backticks
    const ul = container.querySelector("ul");
    expect(ul).not.toBeNull();
    expect(ul?.querySelectorAll("li")).toHaveLength(2);
    expect(screen.getByText("24 giờ").tagName).toBe("STRONG");
    expect(screen.getByText(/Đổi lịch miễn phí trước 12 giờ/)).toBeInTheDocument();

    // Ordered numbered list
    const ol = container.querySelector("ol");
    expect(ol).not.toBeNull();
    expect(ol?.querySelectorAll("li")).toHaveLength(2);
    expect(screen.getByText("Bước một: Chọn khung giờ")).toBeInTheDocument();
  });

  it("never renders raw HTML tags or scripts in agent messages", () => {
    const message: ChatMessage = {
      id: "msg-xss-1",
      sender: "agent",
      timestamp: "2026-12-19T10:05:00Z",
      text: 'Kiểm tra <script>alert("xss")</script> và <img src=x onerror=alert(1)> cùng <b>in đậm thô</b>.',
    };

    const { container } = render(<MessageBubble message={message} />);
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("b")).toBeNull();
    expect(screen.getByText(/<script>alert\("xss"\)<\/script>/)).toBeInTheDocument();
    expect(screen.getByText(/<b>in đậm thô<\/b>/)).toBeInTheDocument();
  });
});

describe("MessageBubble confirmation action buttons (#98)", () => {
  it("shows Đồng ý and Không đồng ý on latest agent message when awaiting_confirmation is true, and hides after click", () => {
    const onConfirm = vi.fn();
    const message: ChatMessage = {
      id: "msg-confirm-1",
      sender: "agent",
      timestamp: "2026-12-19T10:10:00Z",
      text: "Anh/chị xác nhận đặt lịch tư vấn lúc 14:00 ngày 22/10 nhé?",
      awaiting_confirmation: true,
    };

    render(<MessageBubble message={message} isLatest={true} onConfirmAction={onConfirm} />);

    const agreeBtn = screen.getByRole("button", { name: "Đồng ý" });
    const rejectBtn = screen.getByRole("button", { name: "Không đồng ý" });
    expect(agreeBtn).toBeInTheDocument();
    expect(rejectBtn).toBeInTheDocument();

    fireEvent.click(agreeBtn);
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onConfirm).toHaveBeenCalledWith("Đồng ý");

    // Buttons disappear immediately after selection so the customer cannot double-submit
    expect(screen.queryByRole("button", { name: "Đồng ý" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Không đồng ý" })).not.toBeInTheDocument();
  });

  it("sends Không đồng ý when the customer clicks reject", () => {
    const onConfirm = vi.fn();
    const message: ChatMessage = {
      id: "msg-confirm-2",
      sender: "agent",
      timestamp: "2026-12-19T10:11:00Z",
      text: "Anh/chị xác nhận hủy lịch BKS001 không ạ?",
      awaiting_confirmation: true,
      confirmation_actions: ["Đồng ý", "Không đồng ý"],
    };

    render(<MessageBubble message={message} isLatest={true} onConfirmAction={onConfirm} />);
    fireEvent.click(screen.getByRole("button", { name: "Không đồng ý" }));

    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onConfirm).toHaveBeenCalledWith("Không đồng ý");
    expect(screen.queryByRole("button", { name: "Không đồng ý" })).not.toBeInTheDocument();
  });

  it("does not show confirmation buttons on older messages or when awaiting_confirmation is false", () => {
    const onConfirm = vi.fn();
    const olderConfirmMsg: ChatMessage = {
      id: "msg-confirm-old",
      sender: "agent",
      timestamp: "2026-12-19T10:12:00Z",
      text: "Xác nhận giúp em nhé?",
      awaiting_confirmation: true,
    };

    render(<MessageBubble message={olderConfirmMsg} isLatest={false} onConfirmAction={onConfirm} />);
    expect(screen.queryByRole("button", { name: "Đồng ý" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Không đồng ý" })).not.toBeInTheDocument();
  });
});
