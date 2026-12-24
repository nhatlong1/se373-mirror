import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { WidgetHeader } from "./WidgetHeader";
import { UI_TEXT } from "@/config/constants";
import { getWorkspaceProfile, resolveChatTitle, withPublicProfile } from "@/config/workspaces";

describe("WidgetHeader & assistant_name profile resolution (#98)", () => {
  it("prioritizes assistant_name from portal override over brand_name", () => {
    const base = getWorkspaceProfile("moc-mien-florist");
    expect(resolveChatTitle(base)).toBe("Trợ lý Mộc Miên");

    const updated = withPublicProfile(base, {
      brand_name: "Mộc Miên Studio",
      assistant_name: "Bé Miên AI",
    });
    expect(updated.displayName).toBe("Mộc Miên Studio");
    expect(updated.assistantName).toBe("Bé Miên AI");
    expect(resolveChatTitle(updated)).toBe("Bé Miên AI");

    // Falls back to brand displayName when assistantName is blank
    expect(resolveChatTitle({ displayName: "Shop Mới", assistantName: "   " })).toBe("Shop Mới");
  });

  it("displays assistantName as main header title and brandName in subtitle", () => {
    render(
      <WidgetHeader
        title="Mộc Miên Florist"
        assistantName="Trợ lý Mộc Miên"
        subtitle="Mộc Miên Florist"
        isOnline={true}
        onMinimize={vi.fn()}
        onTalkToHuman={vi.fn()}
      />
    );

    expect(screen.getByRole("heading", { level: 1, name: "Trợ lý Mộc Miên" })).toBeInTheDocument();
    expect(screen.getByText(/Mộc Miên Florist/)).toBeInTheDocument();
  });

  it("keeps the New Chat button visible without hidden classes and compacts Talk to Human below 360px", () => {
    const onNewChat = vi.fn();
    const onTalkToHuman = vi.fn();

    render(
      <WidgetHeader
        title="Mộc Miên Florist"
        assistantName="Trợ lý Mộc Miên"
        subtitle="Mộc Miên Florist"
        isOnline={true}
        onMinimize={vi.fn()}
        onTalkToHuman={onTalkToHuman}
        onNewChat={onNewChat}
      />
    );

    const newChatButton = screen.getByRole("button", { name: "Cuộc trò chuyện mới" });
    expect(newChatButton).toBeVisible();
    expect(newChatButton).toHaveClass("flex");
    expect(newChatButton).not.toHaveClass("hidden");
    expect(newChatButton.className).not.toContain("min-[420px]:flex");

    fireEvent.click(newChatButton);
    expect(onNewChat).toHaveBeenCalledTimes(1);

    const talkToHumanButton = screen.getByRole("button", { name: UI_TEXT.TALK_TO_HUMAN });
    expect(talkToHumanButton).toHaveAttribute("aria-label", UI_TEXT.TALK_TO_HUMAN);
    const labelSpan = screen.getByText(UI_TEXT.TALK_TO_HUMAN);
    expect(labelSpan).toHaveClass("sr-only");
    expect(labelSpan).toHaveClass("min-[360px]:not-sr-only");

    fireEvent.click(talkToHumanButton);
    expect(onTalkToHuman).toHaveBeenCalledTimes(1);
  });
});
