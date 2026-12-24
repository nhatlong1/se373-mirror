import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { portalConfigService } from "@/services/portalConfigService";
import { AssistantConfigPanel } from "./AssistantConfigPanel";
import { StickySaveBar, UnsavedChangesProvider } from "./unsavedChanges";

describe("AssistantConfigPanel accessibility", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("uses FieldGroup fieldsets for theme and staff hours with zero nested labels and links validation errors", async () => {
    vi.spyOn(portalConfigService, "getAssistant").mockResolvedValue({
      assistant_name: "Mộc Miên AI",
      greeting: "Xin chào, em là trợ lý AI của tiệm hoa Mộc Miên.",
      greeting_has_ai_notice: true,
      brand_voice: "Luôn xưng em, lịch sự, ngắn gọn và rõ ràng.",
      widget_theme: "light",
      staff_hours: "08:00-21:00",
    });

    const { container } = render(<AssistantConfigPanel workspaceId="ws-1" />);

    const nameInput = await screen.findByLabelText("Tên trợ lý");
    expect(nameInput).toHaveValue("Mộc Miên AI");

    const themeGroup = screen.getByRole("group", { name: "Giao diện khung chat (Widget)" });
    expect(themeGroup.tagName).toBe("FIELDSET");

    const hoursGroup = screen.getByRole("group", { name: "Giờ làm việc của nhân viên CSKH" });
    expect(hoursGroup.tagName).toBe("FIELDSET");
    expect(container.querySelectorAll("label label")).toHaveLength(0);

    // Trigger invalid staff hours error (opens >= closes)
    const startInput = screen.getByLabelText("Giờ bắt đầu");
    const endInput = screen.getByLabelText("Giờ kết thúc");
    fireEvent.change(startInput, { target: { value: "22:00" } });

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Giờ mở phải trước giờ đóng");
    expect(startInput).toHaveAttribute("aria-invalid", "true");
    expect(startInput).toHaveAttribute("aria-describedby", alert.id);
    expect(endInput).toHaveAttribute("aria-invalid", "true");
    expect(endInput).toHaveAttribute("aria-describedby", alert.id);
  });

  it("renders ErrorRetryState on initial load failure and reloads the form when clicking retry", async () => {
    const getAssistant = vi
      .spyOn(portalConfigService, "getAssistant")
      .mockRejectedValueOnce(new Error("Mất kết nối trợ lý"))
      .mockResolvedValueOnce({
        assistant_name: "Mộc Miên AI",
        greeting: "Xin chào, em là trợ lý AI của tiệm hoa Mộc Miên.",
        greeting_has_ai_notice: true,
        brand_voice: "Luôn xưng em, lịch sự, ngắn gọn và rõ ràng.",
        widget_theme: "light",
        staff_hours: "08:00-21:00",
      });

    render(<AssistantConfigPanel workspaceId="ws-1" />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Mất kết nối trợ lý");

    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));

    expect(await screen.findByLabelText("Tên trợ lý")).toHaveValue("Mộc Miên AI");
    expect(getAssistant).toHaveBeenCalledTimes(2);
  });

  it("disables save when clean, shows StickySaveBar on edit, and restores server snapshot on reset", async () => {
    vi.spyOn(portalConfigService, "getAssistant").mockResolvedValue({
      assistant_name: "Mộc Miên AI",
      greeting: "Xin chào, em là trợ lý AI của tiệm hoa Mộc Miên.",
      greeting_has_ai_notice: true,
      brand_voice: "Luôn xưng em, lịch sự, ngắn gọn và rõ ràng.",
      widget_theme: "light",
      staff_hours: "08:00-21:00",
    });

    render(
      <UnsavedChangesProvider>
        <AssistantConfigPanel workspaceId="ws-1" />
        <StickySaveBar />
      </UnsavedChangesProvider>
    );

    const nameInput = await screen.findByLabelText("Tên trợ lý");
    expect(screen.getByRole("button", { name: "Lưu cấu hình" })).toBeDisabled();
    expect(screen.queryByText("Có thay đổi chưa lưu.")).not.toBeInTheDocument();

    fireEvent.change(nameInput, { target: { value: "Mộc Miên Bot" } });
    expect(screen.getByText("Có thay đổi chưa lưu.")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Lưu cấu hình" })[0]).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: "Khôi phục" }));
    expect(nameInput).toHaveValue("Mộc Miên AI");
    expect(screen.queryByText("Có thay đổi chưa lưu.")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lưu cấu hình" })).toBeDisabled();
  });
});
