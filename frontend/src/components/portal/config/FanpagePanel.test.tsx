import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { portalConfigService } from "@/services/portalConfigService";
import { FanpageView } from "@/types/portalConfig";
import { FanpagePanel } from "./FanpagePanel";
import { StickySaveBar, UnsavedChangesProvider } from "./unsavedChanges";

const baseFanpage = (patch: Partial<FanpageView> = {}): FanpageView => ({
  connected: true,
  page_id: "123456789",
  page_name: "Tiệm Hoa Mộc Miên",
  token_saved: true,
  token_updated_at: "2026-01-01T00:00:00Z",
  callback_url: "https://example.com/webhooks/messenger",
  callback_path: "/webhooks/messenger",
  verify_token_configured: true,
  app_secret_configured: true,
  webhook_verified_at: null,
  page_subscribed: null,
  last_check_at: null,
  last_check_ok: null,
  last_checks: [],
  last_message_at: null,
  recent_sends: [],
  ...patch,
});

describe("FanpagePanel — Vietnamese copy and technical disclosure", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("removes internal dev notes and folds webhook path and env vars behind Chi tiết kỹ thuật", async () => {
    vi.spyOn(portalConfigService, "getFanpage").mockResolvedValue(
      baseFanpage({
        page_id: "100200300",
        token_updated_at: "2026-01-01T00:00:00+00:00",
        callback_url: "https://hook.example.com/webhooks/facebook",
        callback_path: "/webhooks/facebook",
        app_secret_configured: false,
        verify_token_configured: false,
        page_subscribed: false,
      })
    );

    render(<FanpagePanel workspaceId="ws-1" />);

    expect(await screen.findByDisplayValue("Tiệm Hoa Mộc Miên")).toBeInTheDocument();

    // No internal team test copy, Graph API Explorer, or backend tunnel restart notes in default view
    expect(screen.queryByText(/Graph API Explorer/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/người của nhóm/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/khởi động lại backend/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/MESSENGER_APP_SECRET/)).not.toBeInTheDocument();
    expect(screen.queryByText(/\/webhooks\/facebook/)).not.toBeInTheDocument();

    // Expand Chi tiết kỹ thuật to inspect webhook path and environment variables
    const disclosures = screen.getAllByRole("button", { name: /Chi tiết kỹ thuật/i });
    disclosures.forEach((btn) => fireEvent.click(btn));

    expect(screen.getByText(/\/webhooks\/facebook/)).toBeInTheDocument();
    expect(screen.getByText(/MESSENGER_APP_SECRET/)).toBeInTheDocument();
  });
});

describe("FanpagePanel unsaved changes and secret handling", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders ErrorRetryState on initial getFanpage failure and reloads on retry", async () => {
    const getFanpage = vi
      .spyOn(portalConfigService, "getFanpage")
      .mockRejectedValueOnce(new Error("Không tải được fanpage"))
      .mockResolvedValueOnce(
        baseFanpage({
          page_name: "Tiệm Hoa Demo",
          callback_url: "https://hook.example.com/webhook",
          callback_path: "/webhook",
          page_subscribed: true,
        })
      );

    render(<FanpagePanel workspaceId="ws-1" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Không tải được fanpage");
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));

    expect(await screen.findByDisplayValue("https://hook.example.com/webhook")).toBeInTheDocument();
    expect(getFanpage).toHaveBeenCalledTimes(2);
  });

  it("shows confirmation notice on successful callback URL copy and manual-copy error notice on clipboard failure", async () => {
    vi.spyOn(portalConfigService, "getFanpage").mockResolvedValue(
      baseFanpage({
        page_name: "Tiệm Hoa Demo",
        callback_url: "https://hook.example.com/webhook",
        callback_path: "/webhook",
        page_subscribed: true,
      })
    );
    const writeText = vi
      .fn()
      .mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(new Error("Clipboard denied"));

    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    render(<FanpagePanel workspaceId="ws-1" />);

    const copyBtn = await screen.findByRole("button", { name: "Sao chép" });
    fireEvent.click(copyBtn);

    expect(await screen.findByRole("status")).toHaveTextContent("Đã copy Callback URL.");
    expect(writeText).toHaveBeenCalledWith("https://hook.example.com/webhook");

    fireEvent.click(copyBtn);
    expect(await screen.findByRole("alert")).toHaveTextContent("Trình duyệt chặn copy");
  });

  it("disables save when clean, tracks dirty edits, and clears plain-text token on reset and save", async () => {
    vi.spyOn(portalConfigService, "getFanpage").mockResolvedValue(baseFanpage());
    const saveSpy = vi
      .spyOn(portalConfigService, "saveFanpage")
      .mockResolvedValue(baseFanpage({ page_name: "Mộc Miên Mới" }));

    render(
      <UnsavedChangesProvider>
        <FanpagePanel workspaceId="ws-1" />
        <StickySaveBar />
      </UnsavedChangesProvider>
    );

    const pageNameInput = await screen.findByLabelText("Tên fanpage (tuỳ chọn)");
    const tokenInput = screen.getByLabelText("Mã truy cập trang (Page token)");
    const saveBtn = screen.getByRole("button", { name: "Lưu fanpage" });

    // Clean state: save disabled, sticky bar hidden
    expect(saveBtn).toBeDisabled();
    expect(screen.queryByText("Có thay đổi chưa lưu.")).not.toBeInTheDocument();

    // Edit page name & enter secret token -> dirty, sticky bar shown
    fireEvent.change(pageNameInput, { target: { value: "Mộc Miên Mới" } });
    fireEvent.change(tokenInput, { target: { value: "EAAG_SECRET_TOKEN" } }); // pragma: allowlist secret
    expect(saveBtn).toBeEnabled();
    expect(screen.getByText("Có thay đổi chưa lưu.")).toBeInTheDocument();

    // Reset via sticky bar -> restores saved values and clears token input
    fireEvent.click(screen.getByRole("button", { name: "Khôi phục" }));
    expect(pageNameInput).toHaveValue("Tiệm Hoa Mộc Miên");
    expect(tokenInput).toHaveValue("");
    expect(saveBtn).toBeDisabled();
    expect(screen.queryByText("Có thay đổi chưa lưu.")).not.toBeInTheDocument();

    // Edit and save -> clears token and hides sticky bar
    fireEvent.change(pageNameInput, { target: { value: "Mộc Miên Mới" } });
    fireEvent.change(tokenInput, { target: { value: "EAAG_SECRET_TOKEN_2" } }); // pragma: allowlist secret
    fireEvent.click(saveBtn);

    await waitFor(() => expect(saveSpy).toHaveBeenCalledTimes(1));
    await waitFor(() => {
      expect(tokenInput).toHaveValue("");
      expect(screen.queryByText("Có thay đổi chưa lưu.")).not.toBeInTheDocument();
      expect(saveBtn).toBeDisabled();
    });
  });

  it("opens ConfirmDialog before disconnecting Fanpage", async () => {
    vi.spyOn(portalConfigService, "getFanpage").mockResolvedValue(baseFanpage());
    const disconnectSpy = vi
      .spyOn(portalConfigService, "disconnectFanpage")
      .mockResolvedValue(baseFanpage({ connected: false, token_saved: false }));

    render(<FanpagePanel workspaceId="ws-1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Gỡ kết nối" }));
    expect(disconnectSpy).not.toHaveBeenCalled();
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();

    const confirmButtons = screen.getAllByRole("button", { name: "Gỡ kết nối" });
    fireEvent.click(confirmButtons[confirmButtons.length - 1]);

    await waitFor(() => expect(disconnectSpy).toHaveBeenCalledWith("ws-1"));
  });
});
