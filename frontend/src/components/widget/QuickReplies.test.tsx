import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { QuickMenuItem } from "@/types";
import { QuickReplies } from "./QuickReplies";

const MENU_ITEMS: QuickMenuItem[] = [
  {
    id: "policy",
    label: "Chính sách đổi trả",
    description: "Xem quy định hoàn tiền",
    children: [
      {
        id: "policy-refund",
        label: "Hoàn tiền trong 7 ngày",
        agentPrompt: "Cho tôi hỏi về chính sách hoàn tiền trong 7 ngày",
      },
      {
        id: "policy-exchange",
        label: "Đổi sản phẩm lỗi",
        agentPrompt: "Làm sao để đổi sản phẩm lỗi?",
      },
    ],
  },
  {
    id: "shipping",
    label: "Thời gian giao hàng",
    agentPrompt: "Thời gian giao hàng mất bao lâu?",
  },
  {
    id: "support",
    label: "Tạo phiếu hỗ trợ",
    action: "open_support_ticket",
  },
];

describe("QuickReplies", () => {
  it("renders a labeled disclosure region instead of role=menu and manages focus on open and Escape", () => {
    render(
      <QuickReplies
        menuItems={MENU_ITEMS}
        onSelect={vi.fn()}
        onOpenSupportTicket={vi.fn()}
      />
    );

    const trigger = screen.getByRole("button", { name: "Menu" });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(trigger).not.toHaveAttribute("aria-haspopup");
    expect(trigger).toHaveAttribute("aria-controls");

    fireEvent.click(trigger);

    expect(trigger).toHaveAttribute("aria-expanded", "true");
    const region = screen.getByRole("region", { name: "Menu câu hỏi nhanh" });
    expect(region).toHaveAttribute("id", trigger.getAttribute("aria-controls"));
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(screen.queryByRole("menuitem")).not.toBeInTheDocument();

    const firstItem = screen.getByRole("button", { name: /Chính sách đổi trả/i });
    expect(firstItem).toHaveFocus();

    fireEvent.keyDown(region, { key: "Escape" });

    expect(screen.queryByRole("region")).not.toBeInTheDocument();
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(trigger).toHaveFocus();
  });

  it("supports ArrowDown, ArrowUp, Home, End navigation and submenu focus movement", () => {
    const onSelect = vi.fn();
    render(
      <QuickReplies
        menuItems={MENU_ITEMS}
        onSelect={onSelect}
        onOpenSupportTicket={vi.fn()}
      />
    );

    const trigger = screen.getByRole("button", { name: "Menu" });
    fireEvent.click(trigger);

    const region = screen.getByRole("region", { name: "Menu câu hỏi nhanh" });
    const item1 = screen.getByRole("button", { name: /Chính sách đổi trả/i });
    const item2 = screen.getByRole("button", { name: /Thời gian giao hàng/i });
    const item3 = screen.getByRole("button", { name: /Tạo phiếu hỗ trợ/i });

    expect(item1).toHaveFocus();

    fireEvent.keyDown(region, { key: "ArrowDown" });
    expect(item2).toHaveFocus();

    fireEvent.keyDown(region, { key: "End" });
    expect(item3).toHaveFocus();

    fireEvent.keyDown(region, { key: "ArrowDown" });
    expect(item1).toHaveFocus();

    fireEvent.keyDown(region, { key: "ArrowUp" });
    expect(item3).toHaveFocus();

    fireEvent.keyDown(region, { key: "Home" });
    expect(item1).toHaveFocus();

    // Drill into submenu
    fireEvent.click(item1);
    expect(screen.getByRole("region", { name: "Chính sách đổi trả" })).toBeInTheDocument();
    const subItem1 = screen.getByRole("button", { name: /Hoàn tiền trong 7 ngày/i });
    expect(subItem1).toHaveFocus();

    // Back button returns to parent level and focuses first item
    const backBtn = screen.getByRole("button", { name: /Quay lại/i });
    expect(backBtn.className).toContain("min-h-6");
    expect(backBtn.className).toContain("min-w-6");
    fireEvent.click(backBtn);
    expect(screen.getByRole("region", { name: "Menu câu hỏi nhanh" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Chính sách đổi trả/i })).toHaveFocus();

    // Selecting leaf item triggers onSelect, closes panel, and restores focus to trigger
    fireEvent.click(screen.getByRole("button", { name: /Thời gian giao hàng/i }));
    expect(onSelect).toHaveBeenCalledWith("Thời gian giao hàng mất bao lâu?");
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it("returns focus to trigger when clicking the close button", () => {
    render(
      <QuickReplies
        menuItems={MENU_ITEMS}
        onSelect={vi.fn()}
        onOpenSupportTicket={vi.fn()}
      />
    );

    const trigger = screen.getByRole("button", { name: "Menu" });
    fireEvent.click(trigger);

    fireEvent.click(screen.getByRole("button", { name: "Đóng menu" }));
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });
});
