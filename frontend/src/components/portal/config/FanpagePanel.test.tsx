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

describe("FanpagePanel — Step 4 Messenger telemetry and Trace Explorer deep-links", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders empty-state Vietnamese copy when last_message_at is null and recent_sends is empty", async () => {
    vi.spyOn(portalConfigService, "getFanpage").mockResolvedValue(
      baseFanpage({ last_message_at: null, recent_sends: [] })
    );

    render(<FanpagePanel workspaceId="ws-1" />);

    expect(await screen.findByText("Hoạt động Messenger gần đây")).toBeInTheDocument();
    expect(screen.getByText("Chưa có tin nhắn nào")).toBeInTheDocument();
    expect(screen.getByText(/Chưa có lượt gửi Messenger nào được ghi nhận/)).toBeInTheDocument();
  });

  it("renders last_message_at, up to 8 recent_sends rows with Vietnamese labels, masked recipient, and trace buttons", async () => {
    const onOpenTraceRun = vi.fn();
    vi.spyOn(portalConfigService, "getFanpage").mockResolvedValue(
      baseFanpage({
        last_message_at: "2026-12-26T07:32:00Z",
        recent_sends: [
          {
            at: "2026-12-26T07:32:00Z",
            kind: "reply",
            status: "sent",
            reason: null,
            detail: "",
            recipient: "…4821",
            run_id: "run-sent-1",
          },
          {
            at: "2026-12-26T06:15:00Z",
            kind: "ticket_update",
            status: "blocked",
            reason: "OUTSIDE_24H_WINDOW",
            detail: "Khách nhắn lần cuối hơn 24 giờ trước",
            recipient: "…9034",
            run_id: "run-blocked-2",
          },
          {
            at: "2026-12-26T04:48:00Z",
            kind: "review_reply",
            status: "failed",
            reason: "GRAPH_ERROR",
            detail: "HTTP 400: OAuthException",
            recipient: "…1152",
            run_id: "run-failed-3",
          },
          {
            at: "2026-12-26T03:05:00Z",
            kind: "greeting",
            status: "sent",
            reason: null,
            detail: "",
            recipient: "…7740",
            run_id: null,
          },
        ],
      })
    );

    render(<FanpagePanel workspaceId="ws-1" onOpenTraceRun={onOpenTraceRun} />);

    expect(await screen.findByText("4 lượt gửi gần nhất")).toBeInTheDocument();
    expect(screen.queryByText("Chưa có tin nhắn nào")).not.toBeInTheDocument();

    // Status pills, kind labels, reason badges, detail text, and masked recipients
    expect(screen.getAllByText("Đã gửi")).toHaveLength(2);
    expect(screen.getByText("Bị chặn")).toBeInTheDocument();
    expect(screen.getByText("Gửi lỗi")).toBeInTheDocument();

    expect(screen.getByText("Trả lời tự động")).toBeInTheDocument();
    expect(screen.getByText("Cập nhật ticket")).toBeInTheDocument();
    expect(screen.getByText("Trả lời sau duyệt")).toBeInTheDocument();
    expect(screen.getByText("Lời chào")).toBeInTheDocument();

    expect(screen.getByText("Ngoài 24 giờ")).toBeInTheDocument();
    expect(screen.getByText("Lỗi Meta Graph API")).toBeInTheDocument();
    expect(screen.getByText("Khách nhắn lần cuối hơn 24 giờ trước")).toBeInTheDocument();
    expect(screen.getByText("HTTP 400: OAuthException")).toBeInTheDocument();

    expect(screen.getByText("Khách …4821")).toBeInTheDocument();
    expect(screen.getByText("Khách …9034")).toBeInTheDocument();
    expect(screen.getByText("Khách …1152")).toBeInTheDocument();
    expect(screen.getByText("Khách …7740")).toBeInTheDocument();

    // No raw enum codes leaked
    expect(screen.queryByText("OUTSIDE_24H_WINDOW")).not.toBeInTheDocument();
    expect(screen.queryByText("GRAPH_ERROR")).not.toBeInTheDocument();
    expect(screen.queryByText("ticket_update")).not.toBeInTheDocument();

    // Only rows with non-null run_id render the trace button (3 of 4 rows)
    const traceButtons = screen.getAllByRole("button", { name: "Xem trace →" });
    expect(traceButtons).toHaveLength(3);

    fireEvent.click(traceButtons[1]);
    expect(onOpenTraceRun).toHaveBeenCalledTimes(1);
    expect(onOpenTraceRun).toHaveBeenCalledWith("run-blocked-2");
  });

  it("translates all 6 backend SendReason codes, 6 SendKind values, and unknown fallbacks without raw enums", async () => {
    vi.spyOn(portalConfigService, "getFanpage").mockResolvedValue(
      baseFanpage({
        last_message_at: "2026-12-26T08:00:00Z",
        recent_sends: [
          { at: "2026-12-26T08:00:00Z", kind: "greeting", status: "blocked", reason: "OUTSIDE_24H_WINDOW", detail: "", recipient: "…0001", run_id: null },
          { at: "2026-12-26T07:59:00Z", kind: "reply", status: "failed", reason: "PAGE_NOT_CONNECTED", detail: "", recipient: "…0002", run_id: null },
          { at: "2026-12-26T07:58:00Z", kind: "review_reply", status: "failed", reason: "NO_PAGE_TOKEN", detail: "", recipient: "…0003", run_id: null },
          { at: "2026-12-26T07:57:00Z", kind: "ticket_update", status: "failed", reason: "GRAPH_ERROR", detail: "", recipient: "…0004", run_id: null },
          { at: "2026-12-26T07:56:00Z", kind: "notice", status: "failed", reason: "NETWORK_ERROR", detail: "", recipient: "…0005", run_id: null },
          { at: "2026-12-26T07:55:00Z", kind: "manual", status: "failed", reason: "EMPTY_TEXT", detail: "", recipient: "…0006", run_id: null },
          { at: "2026-12-26T07:54:00Z", kind: "unknown_kind", status: "failed", reason: "UNKNOWN_REASON_CODE", detail: "", recipient: "…0007", run_id: null },
        ],
      })
    );

    render(<FanpagePanel workspaceId="ws-1" />);

    expect(await screen.findByText("Ngoài 24 giờ")).toBeInTheDocument();
    expect(screen.getByText("Chưa kết nối fanpage")).toBeInTheDocument();
    expect(screen.getByText("Thiếu mã truy cập trang")).toBeInTheDocument();
    expect(screen.getByText("Lỗi Meta Graph API")).toBeInTheDocument();
    expect(screen.getByText("Lỗi kết nối mạng")).toBeInTheDocument();
    expect(screen.getByText("Nội dung trống")).toBeInTheDocument();
    expect(screen.getByText("Lỗi gửi tin nhắn")).toBeInTheDocument();

    expect(screen.getByText("Lời chào")).toBeInTheDocument();
    expect(screen.getByText("Trả lời tự động")).toBeInTheDocument();
    expect(screen.getByText("Trả lời sau duyệt")).toBeInTheDocument();
    expect(screen.getByText("Cập nhật ticket")).toBeInTheDocument();
    expect(screen.getByText("Thông báo")).toBeInTheDocument();
    expect(screen.getByText("Nhân viên gửi")).toBeInTheDocument();
    expect(screen.getByText("Tin nhắn")).toBeInTheDocument();

    for (const raw of [
      "OUTSIDE_24H_WINDOW",
      "PAGE_NOT_CONNECTED",
      "NO_PAGE_TOKEN",
      "GRAPH_ERROR",
      "NETWORK_ERROR",
      "EMPTY_TEXT",
      "UNKNOWN_REASON_CODE",
      "unknown_kind",
    ]) {
      expect(screen.queryByText(raw)).not.toBeInTheDocument();
    }
  });

  it("refreshes telemetry via getFanpage without overwriting dirty Step 1 inputs", async () => {
    const getFanpage = vi
      .spyOn(portalConfigService, "getFanpage")
      .mockResolvedValueOnce(
        baseFanpage({
          page_id: "123456789",
          page_name: "Tiệm Hoa Mộc Miên",
          last_message_at: null,
          recent_sends: [],
        })
      )
      .mockResolvedValueOnce(
        baseFanpage({
          page_id: "123456789",
          page_name: "Tiệm Hoa Mộc Miên",
          last_message_at: "2026-12-26T09:10:00Z",
          recent_sends: [
            {
              at: "2026-12-26T09:10:00Z",
              kind: "reply",
              status: "sent",
              reason: null,
              detail: "",
              recipient: "…5566",
              run_id: "run-fresh-1",
            },
          ],
        })
      );

    render(
      <UnsavedChangesProvider>
        <FanpagePanel workspaceId="ws-1" />
        <StickySaveBar />
      </UnsavedChangesProvider>
    );

    const pageIdInput = await screen.findByLabelText("Mã trang (Page ID)");
    const pageNameInput = screen.getByLabelText("Tên fanpage (tuỳ chọn)");
    const tokenInput = screen.getByLabelText("Mã truy cập trang (Page token)");

    // Make Step 1 dirty
    fireEvent.change(pageIdInput, { target: { value: "999888777" } });
    fireEvent.change(pageNameInput, { target: { value: "Tên Chưa Lưu" } });
    fireEvent.change(tokenInput, { target: { value: "EAAG_UNSAVED_TOKEN" } }); // pragma: allowlist secret
    expect(screen.getByText("Có thay đổi chưa lưu.")).toBeInTheDocument();

    // Click manual refresh in Step 4
    fireEvent.click(screen.getByRole("button", { name: "Làm mới" }));

    await waitFor(() => expect(getFanpage).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("Khách …5566")).toBeInTheDocument();
    expect(screen.getByText("1 lượt gửi gần nhất")).toBeInTheDocument();

    // Dirty Step 1 inputs must remain intact
    expect(pageIdInput).toHaveValue("999888777");
    expect(pageNameInput).toHaveValue("Tên Chưa Lưu");
    expect(tokenInput).toHaveValue("EAAG_UNSAVED_TOKEN"); // pragma: allowlist secret
    expect(screen.getByText("Có thay đổi chưa lưu.")).toBeInTheDocument();
  });
});
