import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { portalConfigService } from "@/services/portalConfigService";
import { FanpagePanel } from "./FanpagePanel";

describe("FanpagePanel — Vietnamese copy and technical disclosure", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("removes internal dev notes and folds webhook path and env vars behind Chi tiết kỹ thuật", async () => {
    vi.spyOn(portalConfigService, "getFanpage").mockResolvedValue({
      connected: true,
      page_id: "100200300",
      page_name: "Tiệm Hoa Mộc Miên",
      token_saved: true,
      token_updated_at: "2026-01-01T00:00:00+00:00",
      callback_url: "https://hook.example.com/webhooks/facebook",
      callback_path: "/webhooks/facebook",
      app_secret_configured: false,
      verify_token_configured: false,
      webhook_verified_at: null,
      page_subscribed: false,
      last_check_at: null,
      last_check_ok: null,
      last_checks: [],
      last_message_at: null,
      recent_sends: [],
    });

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
