import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { CHAT_CONSTANTS, UI_TEXT } from "@/config/constants";
import { ChatInput } from "./ChatInput";

describe("ChatInput", () => {
  it("renders queued-item remove buttons with 24x24px minimum target classes and removes items on click (SC 2.5.8)", () => {
    const onRemoveQueued = vi.fn();
    render(
      <ChatInput
        onSend={vi.fn()}
        queuedMessages={[{ id: "q-1", text: "Giao hàng bao lâu?" }]}
        onRemoveQueued={onRemoveQueued}
      />
    );

    const removeBtn = screen.getByRole("button", {
      name: "Bỏ câu hỏi đang chờ: Giao hàng bao lâu?",
    });
    expect(removeBtn.className).toContain("min-h-6");
    expect(removeBtn.className).toContain("min-w-6");
    expect(removeBtn.className).not.toContain("h-5");
    expect(removeBtn.className).not.toContain("w-5");

    fireEvent.click(removeBtn);
    expect(onRemoveQueued).toHaveBeenCalledWith("q-1");
  });

  it("enforces maxLength and reveals soft character counter at 1,600 chars turning error-colored at 2,000", () => {
    render(<ChatInput onSend={vi.fn()} />);

    const textarea = screen.getByRole("textbox", { name: UI_TEXT.INPUT_LABEL });
    expect(textarea).toHaveAttribute("maxLength", String(CHAT_CONSTANTS.MAX_MESSAGE_LENGTH));

    // Below 1,600 characters: counter stays hidden
    fireEvent.change(textarea, { target: { value: "a".repeat(1599) } });
    expect(screen.queryByText(/\/2000$/)).not.toBeInTheDocument();

    // At 1,600 characters: soft muted counter appears
    fireEvent.change(textarea, { target: { value: "a".repeat(1600) } });
    const softCounter = screen.getByText("1600/2000");
    expect(softCounter).toBeInTheDocument();
    expect(softCounter.className).toContain("text-[var(--w-ink-mute)]");
    expect(softCounter.className).not.toContain("text-[var(--w-error-ink)]");

    // At 2,000 characters: counter switches to error color
    fireEvent.change(textarea, { target: { value: "a".repeat(2000) } });
    const limitCounter = screen.getByText("2000/2000");
    expect(limitCounter).toBeInTheDocument();
    expect(limitCounter.className).toContain("text-[var(--w-error-ink)]");
  });
});
