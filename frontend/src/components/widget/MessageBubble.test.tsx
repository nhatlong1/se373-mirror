import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MessageBubble } from "./MessageBubble";
import { MessageList } from "./MessageList";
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
  it("shows Đồng ý and Không đồng ý on latest agent message, disables while submitting, and hides when awaiting_confirmation becomes false", () => {
    const onConfirm = vi.fn();
    const message: ChatMessage = {
      id: "msg-confirm-1",
      sender: "agent",
      timestamp: "2026-12-19T10:10:00Z",
      text: "Anh/chị xác nhận đặt lịch tư vấn lúc 14:00 ngày 22/10 nhé?",
      awaiting_confirmation: true,
    };

    const { rerender } = render(
      <MessageBubble
        message={message}
        isLatest={true}
        isSubmitting={false}
        onConfirmAction={onConfirm}
      />
    );

    const agreeBtn = screen.getByRole("button", { name: "Đồng ý" });
    const rejectBtn = screen.getByRole("button", { name: "Không đồng ý" });
    expect(agreeBtn).toBeEnabled();
    expect(rejectBtn).toBeEnabled();

    fireEvent.click(agreeBtn);
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onConfirm).toHaveBeenCalledWith("Đồng ý");

    // Buttons stay visible so a failed send can recover, and disable while submitting
    expect(screen.getByRole("button", { name: "Đồng ý" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Không đồng ý" })).toBeInTheDocument();

    rerender(
      <MessageBubble
        message={message}
        isLatest={true}
        isSubmitting={true}
        onConfirmAction={onConfirm}
      />
    );
    expect(screen.getByRole("button", { name: "Đồng ý" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Không đồng ý" })).toBeDisabled();

    // Clicking while submitting does not re-trigger onConfirm
    fireEvent.click(screen.getByRole("button", { name: "Đồng ý" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);

    // Once awaiting_confirmation becomes false after delivery succeeds, buttons hide
    rerender(
      <MessageBubble
        message={{ ...message, awaiting_confirmation: false }}
        isLatest={true}
        isSubmitting={false}
        onConfirmAction={onConfirm}
      />
    );
    expect(screen.queryByRole("button", { name: "Đồng ý" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Không đồng ý" })).not.toBeInTheDocument();
  });

  it("sends Không đồng ý when the customer clicks reject and stays visible until awaiting_confirmation clears", () => {
    const onConfirm = vi.fn();
    const message: ChatMessage = {
      id: "msg-confirm-2",
      sender: "agent",
      timestamp: "2026-12-19T10:11:00Z",
      text: "Anh/chị xác nhận hủy lịch BKS001 không ạ?",
      awaiting_confirmation: true,
      confirmation_actions: ["Đồng ý", "Không đồng ý"],
    };

    render(
      <MessageBubble
        message={message}
        isLatest={true}
        isSubmitting={false}
        onConfirmAction={onConfirm}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Không đồng ý" }));

    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onConfirm).toHaveBeenCalledWith("Không đồng ý");
    expect(screen.getByRole("button", { name: "Không đồng ý" })).toBeInTheDocument();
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

  it("enforces 24x24px minimum target classes on citation toggle and copy buttons (SC 2.5.8)", () => {
    const message: ChatMessage = {
      id: "msg-targets",
      sender: "agent",
      timestamp: "2026-12-19T10:15:00Z",
      text: "Chính sách bảo hành 12 tháng.",
      citations: [
        {
          index: 1,
          doc_id: "warranty.md",
          title: "Bảo hành",
          quote: "Bảo hành 12 tháng cho mọi sản phẩm.",
          source_url: null,
        },
      ],
    };

    render(<MessageBubble message={message} />);

    const quoteBtn = screen.getByRole("button", { name: /Trích dẫn/i });
    expect(quoteBtn.className).toContain("min-h-6");
    expect(quoteBtn.className).toContain("min-w-6");

    const copyBtn = screen.getByRole("button", { name: "Sao chép tin nhắn" });
    expect(copyBtn.className).toContain("min-h-6");
    expect(copyBtn.className).toContain("min-w-6");
    expect(copyBtn.className).not.toContain("h-5");
    expect(copyBtn.className).not.toContain("w-5");
  });
});

describe("MessageBubble error styling and inline retry", () => {
  it("renders system error notices with role=alert and error tokens", () => {
    const errorNotice: ChatMessage = {
      id: "sys-err-1",
      sender: "system",
      variant: "error",
      timestamp: "2026-12-19T10:20:00Z",
      text: "Chưa gửi được tin nhắn. Vui lòng thử lại sau ít phút.",
    };

    render(<MessageBubble message={errorNotice} />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Chưa gửi được tin nhắn. Vui lòng thử lại sau ít phút.");
    expect(alert.className).toContain("text-[var(--w-error-ink)]");
    expect(alert.className).toContain("bg-[var(--w-reject-hover-bg)]");
    expect(alert.className).toContain("border-[var(--w-reject-hover-border)]");
  });

  it("renders neutral system notices without role=alert using accent tokens", () => {
    const infoNotice: ChatMessage = {
      id: "sys-info-1",
      sender: "system",
      variant: "info",
      timestamp: "2026-12-19T10:21:00Z",
      text: "Đã dừng trả lời.",
    };

    render(<MessageBubble message={infoNotice} />);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    const pill = screen.getByText("Đã dừng trả lời.");
    expect(pill.className).toContain("bg-[var(--widget-accent-soft)]");
    expect(pill.className).toContain("text-[var(--w-accent-ink)]");
  });

  it("renders an inline Retry button on failed user messages and calls onRetryMessage with message id", () => {
    const onRetry = vi.fn();
    const failedUserMsg: ChatMessage = {
      id: "user-failed-1",
      sender: "user",
      status: "error",
      timestamp: "2026-12-19T10:22:00Z",
      text: "Kiểm tra đơn hàng DH001 giúp mình",
    };

    render(<MessageBubble message={failedUserMsg} onRetryMessage={onRetry} />);

    const retryBtn = screen.getByRole("button", { name: "Gửi lại tin nhắn" });
    expect(retryBtn).toHaveTextContent("Thử lại");
    expect(retryBtn.className).toContain("min-h-6");
    expect(retryBtn.className).toContain("min-w-6");

    fireEvent.click(retryBtn);
    expect(onRetry).toHaveBeenCalledTimes(1);
    expect(onRetry).toHaveBeenCalledWith("user-failed-1");
  });

  it("does not render Retry button on sent user messages", () => {
    const sentUserMsg: ChatMessage = {
      id: "user-sent-1",
      sender: "user",
      status: "sent",
      timestamp: "2026-12-19T10:23:00Z",
      text: "Xin chào",
    };

    render(<MessageBubble message={sentUserMsg} onRetryMessage={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Gửi lại tin nhắn" })).not.toBeInTheDocument();
  });

  it("keeps confirmation buttons visible on the latest agent message in MessageList even after a failed user send", () => {
    if (!Element.prototype.scrollTo) {
      Element.prototype.scrollTo = vi.fn();
    }
    const onConfirm = vi.fn();
    const onRetry = vi.fn();
    const messages: ChatMessage[] = [
      {
        id: "agent-1",
        sender: "agent",
        timestamp: "2026-12-19T10:24:00Z",
        text: "Anh/chị xác nhận đặt lịch nhé?",
        awaiting_confirmation: true,
      },
      {
        id: "user-err-1",
        sender: "user",
        status: "error",
        timestamp: "2026-12-19T10:24:10Z",
        text: "Đồng ý",
      },
      {
        id: "sys-err-1",
        sender: "system",
        variant: "error",
        relatedMessageId: "user-err-1",
        timestamp: "2026-12-19T10:24:11Z",
        text: "Chưa gửi được tin nhắn. Vui lòng thử lại sau ít phút.",
      },
    ];

    render(
      <MessageList
        messages={messages}
        isLoading={false}
        onConfirmAction={onConfirm}
        onRetryMessage={onRetry}
      />
    );

    expect(screen.getByRole("button", { name: "Đồng ý" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Không đồng ý" })).toBeEnabled();
    expect(screen.getByRole("alert")).toHaveTextContent("Chưa gửi được tin nhắn");
    fireEvent.click(screen.getByRole("button", { name: "Gửi lại tin nhắn" }));
    expect(onRetry).toHaveBeenCalledWith("user-err-1");
  });
});

describe("MessageBubble ticket and review metadata badges", () => {
  it("renders ticket ID and ticket status badges when text does not already include #<ticket_id>", () => {
    const message: ChatMessage = {
      id: "agent-ticket-1",
      sender: "agent",
      timestamp: "2026-12-19T10:30:00Z",
      text: "Nhân viên đã tiếp nhận yêu cầu và sẽ gọi lại cho anh/chị trong 15 phút.",
      ticket_id: "TK-402",
      ticket_status: "open",
    };

    render(<MessageBubble message={message} />);

    expect(screen.getByText("#TK-402")).toBeInTheDocument();
    expect(screen.getByText("Mới tiếp nhận")).toBeInTheDocument();
  });

  it("avoids duplicating #<ticket_id> badge when message text already includes #<ticket_id>", () => {
    const message: ChatMessage = {
      id: "agent-ticket-2",
      sender: "agent",
      timestamp: "2026-12-19T10:31:00Z",
      text: "Dạ, yêu cầu bổ sung của anh/chị đã được cập nhật vào phiếu hỗ trợ #TK-402.",
      ticket_id: "TK-402",
      ticket_status: "in_progress",
    };

    render(<MessageBubble message={message} />);

    expect(screen.queryByText("#TK-402")).not.toBeInTheDocument();
    expect(screen.getByText("Đang xử lý")).toBeInTheDocument();
  });

  it("renders review status badges for approved, edited, and rejected review updates", () => {
    const { rerender } = render(
      <MessageBubble
        message={{
          id: "rev-1",
          sender: "agent",
          timestamp: "2026-12-19T10:32:00Z",
          text: "Phản hồi đã được kiểm tra.",
          review_status: "approved",
        }}
      />
    );
    expect(screen.getByText("Nhân viên đã duyệt")).toBeInTheDocument();

    rerender(
      <MessageBubble
        message={{
          id: "rev-2",
          sender: "agent",
          timestamp: "2026-12-19T10:33:00Z",
          text: "Phản hồi đã được chỉnh sửa.",
          review_status: "edited",
        }}
      />
    );
    expect(screen.getByText("Nhân viên đã chỉnh sửa")).toBeInTheDocument();

    rerender(
      <MessageBubble
        message={{
          id: "rev-3",
          sender: "agent",
          timestamp: "2026-12-19T10:34:00Z",
          text: "Nhân viên phản hồi trực tiếp.",
          review_status: "rejected",
        }}
      />
    );
    expect(screen.getByText("Phản hồi từ nhân viên")).toBeInTheDocument();
  });

  it("handles unknown ticket_status and review_status values gracefully without throwing", () => {
    const message: ChatMessage = {
      id: "agent-unknown-status",
      sender: "agent",
      timestamp: "2026-12-19T10:35:00Z",
      text: "Cập nhật trạng thái mới.",
      ticket_status: "escalated_tier2",
      review_status: "auto_verified",
    };

    render(<MessageBubble message={message} />);

    expect(screen.getByText("Escalated tier2")).toBeInTheDocument();
    expect(screen.getByText("Auto verified")).toBeInTheDocument();
  });
});

describe("MessageBubble memoization and streaming render-count performance", () => {
  it("renders historical MessageBubble instances zero times on streaming chunks 2 through N in a 50-message thread", () => {
    if (!Element.prototype.scrollTo) {
      Element.prototype.scrollTo = vi.fn();
    }

    const memoBubble = MessageBubble as unknown as {
      $$typeof?: symbol;
      type?: (props: React.ComponentProps<typeof MessageBubble>) => React.ReactNode;
    };
    expect(memoBubble.$$typeof).toBe(Symbol.for("react.memo"));
    expect(typeof memoBubble.type).toBe("function");

    const originalType = memoBubble.type!;
    const renderCounts = new Map<string, number>();
    memoBubble.type = (props) => {
      renderCounts.set(props.message.id, (renderCounts.get(props.message.id) ?? 0) + 1);
      return originalType(props);
    };

    try {
      const history: ChatMessage[] = Array.from({ length: 50 }, (_, idx) => ({
        id: `hist-${idx}`,
        sender: idx % 2 === 0 ? "user" : "agent",
        timestamp: `2026-12-19T10:${String(idx % 60).padStart(2, "0")}:00Z`,
        text:
          idx % 2 === 0
            ? `Tin nhắn lịch sử số ${idx}`
            : `Phản hồi **lịch sử** số ${idx}\n- Mục ${idx}`,
      }));

      const onConfirm = vi.fn();
      const onRetry = vi.fn();

      const { rerender } = render(
        <MessageList
          messages={history}
          isLoading={false}
          assistantName="Trợ lý Mộc Miên"
          onConfirmAction={onConfirm}
          onRetryMessage={onRetry}
        />
      );

      // Chunk 1: append new streaming agent bubble and flip isLoading -> true
      const streamingId = "stream-agent-1";
      let currentMessages: ChatMessage[] = [
        ...history,
        {
          id: streamingId,
          sender: "agent",
          timestamp: "2026-12-19T11:00:00Z",
          text: "Phần 1 của câu trả lời.",
        },
      ];

      rerender(
        <MessageList
          messages={currentMessages}
          isLoading={true}
          assistantName="Trợ lý Mộc Miên"
          onConfirmAction={onConfirm}
          onRetryMessage={onRetry}
        />
      );

      // Reset render counts after chunk 1 so we measure chunks 2..N strictly
      renderCounts.clear();

      // Chunks 2 through 5 replace the messages array while preserving historical item references
      for (let chunk = 2; chunk <= 5; chunk += 1) {
        currentMessages = currentMessages.map((m) =>
          m.id === streamingId
            ? { ...m, text: `${m.text}\n\nPhần ${chunk} đang truyền tới.` }
            : m
        );
        rerender(
          <MessageList
            messages={currentMessages}
            isLoading={true}
            assistantName="Trợ lý Mộc Miên"
            onConfirmAction={onConfirm}
            onRetryMessage={onRetry}
          />
        );
      }

      for (const msg of history) {
        expect(renderCounts.get(msg.id) ?? 0).toBe(0);
      }
      expect(renderCounts.get(streamingId)).toBe(4);

      // Stream completes (isLoading: true -> false) with no pending confirmation:
      // historical bubbles must still skip rerendering because isSubmitting stays false.
      renderCounts.clear();
      rerender(
        <MessageList
          messages={currentMessages}
          isLoading={false}
          assistantName="Trợ lý Mộc Miên"
          onConfirmAction={onConfirm}
          onRetryMessage={onRetry}
        />
      );

      for (const msg of history) {
        expect(renderCounts.get(msg.id) ?? 0).toBe(0);
      }
      expect(renderCounts.get(streamingId) ?? 0).toBe(0);
    } finally {
      memoBubble.type = originalType;
    }
  });

  it("scopes isSubmitting only to the latest agent message with awaiting_confirmation", () => {
    if (!Element.prototype.scrollTo) {
      Element.prototype.scrollTo = vi.fn();
    }

    const memoBubble = MessageBubble as unknown as {
      type?: (props: React.ComponentProps<typeof MessageBubble>) => React.ReactNode;
    };
    const originalType = memoBubble.type!;
    const renderCounts = new Map<string, number>();
    memoBubble.type = (props) => {
      renderCounts.set(props.message.id, (renderCounts.get(props.message.id) ?? 0) + 1);
      return originalType(props);
    };

    try {
      const messages: ChatMessage[] = [
        {
          id: "older-msg",
          sender: "user",
          timestamp: "2026-12-19T10:00:00Z",
          text: "Hủy lịch giúp em",
        },
        {
          id: "confirm-msg",
          sender: "agent",
          timestamp: "2026-12-19T10:01:00Z",
          text: "Anh/chị xác nhận hủy lịch nhé?",
          awaiting_confirmation: true,
        },
      ];
      const onConfirm = vi.fn();
      const onRetry = vi.fn();

      const { rerender } = render(
        <MessageList
          messages={messages}
          isLoading={false}
          onConfirmAction={onConfirm}
          onRetryMessage={onRetry}
        />
      );

      expect(screen.getByRole("button", { name: "Đồng ý" })).toBeEnabled();
      renderCounts.clear();

      rerender(
        <MessageList
          messages={messages}
          isLoading={true}
          onConfirmAction={onConfirm}
          onRetryMessage={onRetry}
        />
      );

      expect(screen.getByRole("button", { name: "Đồng ý" })).toBeDisabled();
      expect(renderCounts.get("older-msg") ?? 0).toBe(0);
      expect(renderCounts.get("confirm-msg")).toBe(1);
    } finally {
      memoBubble.type = originalType;
    }
  });
});
