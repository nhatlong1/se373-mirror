import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { portalConfigService } from "@/services/portalConfigService";
import { FanpageView } from "@/types/portalConfig";
import { FanpagePanel } from "./FanpagePanel";

const sampleFanpage: FanpageView = {
  connected: true,
  page_id: "123456789",
  page_name: "Tiệm Hoa Demo",
  token_saved: true,
  token_updated_at: "2026-01-01T00:00:00Z",
  callback_url: "https://hook.example.com/webhook",
  callback_path: "/webhook",
  app_secret_configured: true,
  verify_token_configured: true,
  webhook_verified_at: null,
  page_subscribed: true,
  last_check_at: null,
  last_check_ok: null,
  last_checks: [],
  last_message_at: null,
  recent_sends: [],
};

describe("FanpagePanel error recovery and callback URL copy feedback", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders ErrorRetryState on initial getFanpage failure and reloads on retry", async () => {
    const getFanpage = vi
      .spyOn(portalConfigService, "getFanpage")
      .mockRejectedValueOnce(new Error("Không tải được fanpage"))
      .mockResolvedValueOnce(sampleFanpage);

    render(<FanpagePanel workspaceId="ws-1" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Không tải được fanpage");
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));

    expect(await screen.findByDisplayValue("https://hook.example.com/webhook")).toBeInTheDocument();
    expect(getFanpage).toHaveBeenCalledTimes(2);
  });

  it("shows confirmation notice on successful callback URL copy and manual-copy error notice on clipboard failure", async () => {
    vi.spyOn(portalConfigService, "getFanpage").mockResolvedValue(sampleFanpage);
    const writeText = vi
      .fn()
      .mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(new Error("Clipboard denied"));

    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    render(<FanpagePanel workspaceId="ws-1" />);

    const copyBtn = await screen.findByRole("button", { name: "Copy" });
    fireEvent.click(copyBtn);

    expect(await screen.findByRole("status")).toHaveTextContent("Đã copy Callback URL.");
    expect(writeText).toHaveBeenCalledWith("https://hook.example.com/webhook");

    fireEvent.click(copyBtn);
    expect(await screen.findByRole("alert")).toHaveTextContent("Trình duyệt chặn copy");
  });
});
