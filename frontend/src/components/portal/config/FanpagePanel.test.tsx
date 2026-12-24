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
});
