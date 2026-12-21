import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { portalConfigService } from "@/services/portalConfigService";
import { BusinessApiCheckResult, BusinessApiView, BusinessConfigView, GenericToolStatus } from "@/types/portalConfig";
import { BusinessConfigPanel } from "./BusinessConfigPanel";

const WS = "ws-test";

const business = (name: string): BusinessConfigView => ({
  brand_name: "Tiệm hoa Mộc Miên",
  hotline: "0912345678",
  zalo: null,
  kb_relevance_threshold: 0.3,
  profile_retention_days: 30,
  approval_thresholds: [],
  api_profile: { name, industry: "Hoa tươi", timezone: "Asia/Ho_Chi_Minh", locations: [] },
});

const apiView = (patch: Partial<BusinessApiView> = {}): BusinessApiView => ({
  connected: true,
  business_api_url: "https://api.example.com",
  token_saved: true,
  meta_synced: true,
  api_profile: { name: "Mộc Miên", industry: "Hoa tươi", timezone: "Asia/Ho_Chi_Minh" },
  capabilities: null,
  ...patch,
});

const genericTools: GenericToolStatus[] = [
  { name: "get_booking", label: "Tra cứu lịch hẹn", endpoint: "POST /get_booking", capability: "booking", description: "Tra lịch theo mã + SĐT", write: false, enabled: true },
  { name: "create_booking", label: "Đặt lịch", endpoint: "POST /create_booking", capability: "booking", description: "Đặt lịch", write: true, enabled: true },
  {
    name: "check_stock",
    label: "Kiểm tra tồn kho",
    endpoint: "POST /check_stock",
    capability: "stock",
    description: "Tồn kho theo từ khoá / mã sản phẩm",
    write: false,
    enabled: false,
    reason: "not_declared",
    reason_text: "/meta chưa khai báo nhóm stock (tồn kho)",
  },
];

const checkResult: BusinessApiCheckResult = {
  ok: true,
  checked_at: "2026-01-01T00:00:00+00:00",
  checks: [
    { key: "url_configured", label: "Đã cấu hình địa chỉ", ok: true, detail: "https://api.example.com" },
    { key: "reachable", label: "/meta phản hồi", ok: true, detail: "HTTP 200" },
    { key: "contract_valid", label: "Hợp đồng /meta hợp lệ", ok: true, detail: "workspace_id khớp" },
  ],
  api_profile: { name: "Mộc Miên", industry: "Hoa tươi", timezone: "Asia/Ho_Chi_Minh" },
  capabilities: {
    has_order: true,
    has_booking: true,
    has_stock: false,
    request_types: ["refund"],
    enabled_tools: ["get_booking", "create_booking"],
    booking_extra_fields: [
      { name: "party_size", label: "Số người", type: "int", required: true, choices: null, description: "Số khách" },
      { name: "bouquet", label: "Loại hoa", type: "enum", required: false, choices: ["Hồng", "Ly"] },
    ],
  },
  generic_tools: genericTools,
};

describe("BusinessConfigPanel — Business API", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders the Business API inputs and the saved-key badge", async () => {
    vi.spyOn(portalConfigService, "getBusiness").mockResolvedValue(business("Mộc Miên"));
    vi.spyOn(portalConfigService, "getBusinessApi").mockResolvedValue(apiView());

    render(<BusinessConfigPanel workspaceId={WS} />);

    expect(await screen.findByLabelText(/Base URL của Business API/)).toBeInTheDocument();
    expect(screen.getByLabelText(/API Key \/ Token/)).toHaveAttribute("type", "password");
    expect(screen.getByText("Đã lưu khoá")).toBeInTheDocument();
    expect(screen.getByText("Để trống để giữ khoá cũ")).toBeInTheDocument();
    expect(screen.getByLabelText("Xoá khoá đã lưu")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Ngắt kết nối" })).toBeInTheDocument();
  });

  it("saves the Business API (PUT) and clears the token input afterwards", async () => {
    vi.spyOn(portalConfigService, "getBusiness").mockResolvedValue(business("Mộc Miên"));
    vi.spyOn(portalConfigService, "getBusinessApi").mockResolvedValue(apiView({ token_saved: false }));
    const save = vi
      .spyOn(portalConfigService, "saveBusinessApi")
      .mockResolvedValue(apiView({ business_api_url: "https://api.other.vn", token_saved: true }));

    render(<BusinessConfigPanel workspaceId={WS} />);

    const urlInput = await screen.findByLabelText(/Base URL của Business API/);
    const tokenInput = screen.getByLabelText(/API Key \/ Token/);
    fireEvent.change(urlInput, { target: { value: "https://api.other.vn" } });
    fireEvent.change(tokenInput, { target: { value: "secret-token" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu kết nối" }));

    await waitFor(() =>
      expect(save).toHaveBeenCalledWith(WS, {
        business_api_url: "https://api.other.vn",
        business_api_token: "secret-token",
        clear_token: false,
      })
    );
    await waitFor(() => expect(tokenInput).toHaveValue(""));
    expect(screen.getByText("Đã lưu khoá")).toBeInTheDocument();
  });

  it("rejects a non-http(s) base URL before calling the API", async () => {
    vi.spyOn(portalConfigService, "getBusiness").mockResolvedValue(business("Mộc Miên"));
    vi.spyOn(portalConfigService, "getBusinessApi").mockResolvedValue(apiView({ token_saved: false }));
    const save = vi.spyOn(portalConfigService, "saveBusinessApi");

    render(<BusinessConfigPanel workspaceId={WS} />);

    const urlInput = await screen.findByLabelText(/Base URL của Business API/);
    fireEvent.change(urlInput, { target: { value: "ftp://api.example.com" } });
    expect(screen.getByText("Chỉ nhận http:// hoặc https://")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lưu kết nối" })).toBeDisabled();

    fireEvent.change(urlInput, { target: { value: "https://user:pass@api.example.com" } }); // pragma: allowlist secret
    expect(screen.getByText("Không được nhúng tài khoản/mật khẩu vào địa chỉ")).toBeInTheDocument();
    expect(save).not.toHaveBeenCalled();
  });

  it("checks /meta, re-fetches both configs and shows tools + extra fields", async () => {
    const getBusiness = vi
      .spyOn(portalConfigService, "getBusiness")
      .mockResolvedValueOnce(business("Mộc Miên"))
      .mockResolvedValueOnce(business("Mộc Miên sau đồng bộ"));
    const getBusinessApi = vi
      .spyOn(portalConfigService, "getBusinessApi")
      .mockResolvedValueOnce(apiView({ capabilities: null }))
      .mockResolvedValueOnce(
        apiView({ capabilities: checkResult.capabilities, api_profile: checkResult.api_profile, generic_tools: genericTools })
      );
    const check = vi.spyOn(portalConfigService, "checkBusinessApi").mockResolvedValue(checkResult);

    render(<BusinessConfigPanel workspaceId={WS} />);

    fireEvent.click(await screen.findByRole("button", { name: /Kiểm tra & Đồng bộ/ }));

    await waitFor(() => expect(check).toHaveBeenCalledWith(WS));
    await waitFor(() => expect(getBusiness).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(getBusinessApi).toHaveBeenCalledTimes(2));

    expect(await screen.findByText("Tra cứu lịch hẹn")).toBeInTheDocument();
    expect(screen.getByText("Đặt lịch")).toBeInTheDocument();
    expect(screen.getByText("2/3 đang bật")).toBeInTheDocument();
    expect(screen.getByText("/meta chưa khai báo nhóm stock (tồn kho)")).toBeInTheDocument();
    expect(screen.getByText("Số người")).toBeInTheDocument();
    expect(screen.getByText("Bắt buộc")).toBeInTheDocument();
    expect(screen.getByText("Hồng")).toBeInTheDocument();
    expect(screen.getByText("/meta phản hồi")).toBeInTheDocument();
  });

  it("keeps the business form usable when the Business API call fails", async () => {
    vi.spyOn(portalConfigService, "getBusiness").mockResolvedValue(business("Mộc Miên"));
    vi.spyOn(portalConfigService, "getBusinessApi").mockRejectedValue(new Error("boom"));

    render(<BusinessConfigPanel workspaceId={WS} />);

    expect(await screen.findByDisplayValue("Tiệm hoa Mộc Miên")).toBeInTheDocument();
    expect(await screen.findByText("Chưa kết nối")).toBeInTheDocument();
    expect(screen.getByText(/FAQ và Ticket đã hoạt động ngay/)).toBeInTheDocument();
  });

  it("populates the Base URL input when getBusinessApi resolves after getBusiness", async () => {
    let resolveApi!: (value: BusinessApiView) => void;
    const delayedApi = new Promise<BusinessApiView>((resolve) => {
      resolveApi = resolve;
    });
    vi.spyOn(portalConfigService, "getBusiness").mockResolvedValue(business("Mộc Miên"));
    vi.spyOn(portalConfigService, "getBusinessApi").mockReturnValue(delayedApi);

    render(<BusinessConfigPanel workspaceId={WS} />);

    const urlInput = await screen.findByLabelText(/Base URL của Business API/);
    expect(urlInput).toHaveValue("");

    resolveApi(apiView({ business_api_url: "https://delayed.example.com" }));

    await waitFor(() => expect(urlInput).toHaveValue("https://delayed.example.com"));
  });
});
