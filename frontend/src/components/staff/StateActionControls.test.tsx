import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { StateActionControls } from "./StateActionControls";

describe("StateActionControls", () => {
  it("blocks illegal transitions and submits the selected legal transition", async () => {
    const onTransition = vi.fn().mockResolvedValue(undefined);
    const { container } = render(
      <StateActionControls currentStatus="open" isSubmitting={false} onTransition={onTransition} />
    );

    const resolveButton = screen.getByRole("button", { name: /Giải quyết/ });
    expect(resolveButton).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: /Tiếp nhận \/ Xử lý/ }));
    fireEvent.change(container.querySelector("textarea") as HTMLTextAreaElement, {
      target: { value: "Đã gọi khách" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Cập nhật tiến độ ticket" }));

    expect(onTransition).toHaveBeenCalledWith("in_progress", "Đã gọi khách", true);
  });
});
