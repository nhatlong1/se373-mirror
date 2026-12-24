import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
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
});
