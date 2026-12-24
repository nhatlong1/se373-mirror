import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { portalConfigService } from "@/services/portalConfigService";
import { customerProfileService } from "@/services/customerProfileService";
import { BusinessApiCheckResult, BusinessApiView, BusinessConfigView, GenericToolStatus } from "@/types/portalConfig";
import { BusinessConfigPanel } from "./BusinessConfigPanel";
import { StickySaveBar, UnsavedChangesProvider } from "./unsavedChanges";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
}));

const WS = "ws-test";

const business = (name: string): BusinessConfigView => ({
  brand_name: "Tiệm hoa Mộc Miên",
  hotline: "0912345678",
  zalo: null,
  kb_relevance_threshold: 0.3,
  profile_retention_days: 30,
  review_triggers: ["complaint", "refund_return", "human_request", "angry", "ungrounded_facts"],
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

  it("keeps the business form usable and renders ErrorRetryState in BusinessApiCard when getBusinessApi fails", async () => {
    vi.spyOn(portalConfigService, "getBusiness").mockResolvedValue(business("Mộc Miên"));
    const getApi = vi
      .spyOn(portalConfigService, "getBusinessApi")
      .mockRejectedValueOnce(new Error("boom"))
      .mockResolvedValueOnce(apiView({ business_api_url: "https://recovered.example.com" }));

    render(<BusinessConfigPanel workspaceId={WS} />);

    const brandInput = await screen.findByDisplayValue("Tiệm hoa Mộc Miên");
    expect(brandInput).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toHaveTextContent("boom");
    expect(screen.queryByText("Chưa kết nối")).not.toBeInTheDocument();
    expect(screen.queryByText(/FAQ và Ticket đã hoạt động ngay/)).not.toBeInTheDocument();

    // Edit unsaved form field before retrying getBusinessApi
    fireEvent.change(brandInput, { target: { value: "Tiệm hoa chưa lưu" } });
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));

    await waitFor(() => expect(getApi).toHaveBeenCalledTimes(2));
    expect(await screen.findByDisplayValue("https://recovered.example.com")).toBeInTheDocument();
    // Unsaved form input in BusinessConfigPanel must be preserved
    expect(screen.getByDisplayValue("Tiệm hoa chưa lưu")).toBeInTheDocument();
  });

  it("renders ErrorRetryState when getBusiness fails and reloads on retry", async () => {
    const getBiz = vi
      .spyOn(portalConfigService, "getBusiness")
      .mockRejectedValueOnce(new Error("Lỗi tải doanh nghiệp"))
      .mockResolvedValueOnce(business("Mộc Miên"));
    vi.spyOn(portalConfigService, "getBusinessApi").mockResolvedValue(apiView());

    render(<BusinessConfigPanel workspaceId={WS} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Lỗi tải doanh nghiệp");
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));

    expect(await screen.findByDisplayValue("Tiệm hoa Mộc Miên")).toBeInTheDocument();
    expect(getBiz).toHaveBeenCalledTimes(2);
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

describe("BusinessConfigPanel — review triggers", () => {
  const LABELS = ["Khiếu nại", "Hoàn tiền / đổi trả", "Yêu cầu gặp nhân viên", "Khách bức xúc", "Dữ liệu chưa khớp hệ thống"];

  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(portalConfigService, "getBusinessApi").mockResolvedValue(apiView());
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("shows the five triggers as checkboxes and no money threshold table", async () => {
    vi.spyOn(portalConfigService, "getBusiness").mockResolvedValue({
      ...business("Mộc Miên"),
      review_triggers: ["complaint", "angry"],
    });

    render(<BusinessConfigPanel workspaceId={WS} />);

    expect(await screen.findByText("Duyệt phản hồi trước khi gửi khách")).toBeInTheDocument();
    const checked = LABELS.map((label) => (screen.getByLabelText(new RegExp(label)) as HTMLInputElement).checked);
    expect(checked).toEqual([true, false, false, true, false]);
    expect(screen.queryByText(/Ngưỡng duyệt yêu cầu liên quan tới tiền/)).not.toBeInTheDocument();
    expect(screen.queryByText("Ngưỡng (VND)")).not.toBeInTheDocument();
  });

  it("saves the chosen triggers in a fixed order, without approval thresholds", async () => {
    vi.spyOn(portalConfigService, "getBusiness").mockResolvedValue({
      ...business("Mộc Miên"),
      review_triggers: ["angry"],
    });
    const save = vi
      .spyOn(portalConfigService, "saveBusiness")
      .mockImplementation(async (_ws, body) => ({ ...business("Mộc Miên"), review_triggers: body.review_triggers }));

    render(<BusinessConfigPanel workspaceId={WS} />);

    fireEvent.click(await screen.findByLabelText(/Dữ liệu chưa khớp hệ thống/));
    fireEvent.click(screen.getByLabelText(/Khiếu nại/));
    fireEvent.click(screen.getByLabelText(/Khách bức xúc/));
    fireEvent.click(screen.getByRole("button", { name: "Lưu cấu hình" }));

    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    const body = save.mock.calls[0][1];
    expect(body.review_triggers).toEqual(["complaint", "ungrounded_facts"]);
    expect(body).not.toHaveProperty("approval_thresholds");
    expect(await screen.findByText(/điều kiện duyệt mới từ câu hỏi kế tiếp/)).toBeInTheDocument();
  });

  it("can turn every trigger off", async () => {
    vi.spyOn(portalConfigService, "getBusiness").mockResolvedValue(business("Mộc Miên"));
    const save = vi
      .spyOn(portalConfigService, "saveBusiness")
      .mockImplementation(async (_ws, body) => ({ ...business("Mộc Miên"), review_triggers: body.review_triggers }));

    render(<BusinessConfigPanel workspaceId={WS} />);

    await screen.findByText("Duyệt phản hồi trước khi gửi khách");
    for (const label of LABELS) fireEvent.click(screen.getByLabelText(new RegExp(label)));
    fireEvent.click(screen.getByRole("button", { name: "Lưu cấu hình" }));

    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save.mock.calls[0][1].review_triggers).toEqual([]);
  });

  it("opens ConfirmDialog in typed-slug mode for workspace deletion and dismisses on Escape", async () => {
    vi.spyOn(portalConfigService, "getBusiness").mockResolvedValue(business("Mộc Miên"));

    render(<BusinessConfigPanel workspaceId={WS} />);

    const deleteBtn = await screen.findByRole("button", { name: "Xóa doanh nghiệp" });
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();

    fireEvent.click(deleteBtn);
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    const slugInput = screen.getByLabelText("Xác nhận mã doanh nghiệp cần xóa");
    const confirmDeleteBtn = screen.getByRole("button", { name: "Xác nhận xóa vĩnh viễn" });
    expect(confirmDeleteBtn).toBeDisabled();

    fireEvent.change(slugInput, { target: { value: "wrong-slug" } });
    expect(confirmDeleteBtn).toBeDisabled();

    fireEvent.change(slugInput, { target: { value: WS } });
    expect(confirmDeleteBtn).toBeEnabled();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("renders multi-control rows as FieldGroup fieldsets with zero nested labels and links Field errors", async () => {
    vi.spyOn(portalConfigService, "getBusiness").mockResolvedValue(business("Mộc Miên"));

    const { container } = render(<BusinessConfigPanel workspaceId={WS} />);

    const thresholdGroup = await screen.findByRole("group", { name: /Ngưỡng điểm liên quan/ });
    expect(thresholdGroup.tagName).toBe("FIELDSET");
    expect(screen.getByLabelText("Ngưỡng điểm liên quan")).toHaveAttribute("type", "range");
    expect(screen.getByLabelText("Ngưỡng điểm liên quan (nhập số)")).toHaveAttribute("type", "number");

    const apiKeyGroup = screen.getByRole("group", { name: "API Key / Token" });
    expect(apiKeyGroup.tagName).toBe("FIELDSET");
    expect(container.querySelectorAll("label label")).toHaveLength(0);

    // Clearing brand_name triggers role="alert" linked via aria-invalid and aria-describedby
    const brandInput = screen.getByLabelText("Tên hiển thị");
    fireEvent.change(brandInput, { target: { value: "   " } });
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Cần tên doanh nghiệp");
    expect(brandInput).toHaveAttribute("aria-invalid", "true");
    expect(brandInput).toHaveAttribute("aria-describedby", alert.id);
  });

  it("aggregates dirty state from BusinessApiCard and BusinessConfigPanel and clears API token on reset", async () => {
    vi.spyOn(portalConfigService, "getBusiness").mockResolvedValue(business("Mộc Miên"));
    vi.spyOn(portalConfigService, "getBusinessApi").mockResolvedValue(apiView({ token_saved: false }));

    render(
      <UnsavedChangesProvider>
        <BusinessConfigPanel workspaceId={WS} />
        <StickySaveBar />
      </UnsavedChangesProvider>
    );

    const brandInput = await screen.findByLabelText("Tên hiển thị");
    const urlInput = screen.getByLabelText(/Base URL của Business API/);
    const tokenInput = screen.getByLabelText(/API Key \/ Token/);

    // Clean state: both save buttons disabled, sticky bar hidden
    expect(screen.getByRole("button", { name: "Lưu cấu hình" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Lưu kết nối" })).toBeDisabled();
    expect(screen.queryByRole("region", { name: "Thao tác lưu cấu hình" })).not.toBeInTheDocument();

    // Edit both BusinessApiCard and BusinessConfigPanel
    fireEvent.change(urlInput, { target: { value: "https://api.updated.vn" } });
    fireEvent.change(tokenInput, { target: { value: "secret-key-123" } }); // pragma: allowlist secret
    fireEvent.change(brandInput, { target: { value: "Tiệm Hoa Mới" } });

    expect(screen.getByRole("region", { name: "Thao tác lưu cấu hình" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lưu kết nối" })).toBeEnabled();

    // Reset via sticky bar reverts both panels and clears plain-text token
    fireEvent.click(screen.getByRole("button", { name: "Khôi phục" }));
    expect(urlInput).toHaveValue("https://api.example.com");
    expect(tokenInput).toHaveValue("");
    expect(brandInput).toHaveValue("Tiệm hoa Mộc Miên");
    expect(screen.queryByRole("region", { name: "Thao tác lưu cấu hình" })).not.toBeInTheDocument();
  });
});

describe("BusinessConfigPanel — customer profile lookup", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(portalConfigService, "getBusiness").mockResolvedValue(business("Mộc Miên"));
    vi.spyOn(portalConfigService, "getBusinessApi").mockResolvedValue(apiView());
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("looks up a customer profile by customer_id, opens CustomerProfileDrawer, and erases after confirmation without marking business config dirty", async () => {
    const getProfileSpy = vi.spyOn(customerProfileService, "getProfile").mockResolvedValue({
      workspace_id: WS,
      customer_id: "0912345678",
      full_name: "Nguyễn Minh Anh",
      salutation: "chị",
      preferred_services: ["Giỏ hoa khai trương"],
      ticket_history: ["TCK-MM-200"],
      attributes: { preferred_florist: "Lan" },
      created_at: "2026-01-01T08:00:00Z",
      updated_at: "2026-01-02T08:00:00Z",
      last_interaction_at: "2026-01-03T08:00:00Z",
      retention_days: 30,
    });
    const deleteMessage = `Hồ sơ của khách hàng '0912345678' đã được xóa hoàn toàn khỏi workspace '${WS}'.`;
    const deleteProfileSpy = vi.spyOn(customerProfileService, "deleteProfile").mockResolvedValue({
      status: "deleted",
      workspace_id: WS,
      customer_id: "0912345678",
      message: deleteMessage,
    });

    render(
      <UnsavedChangesProvider>
        <BusinessConfigPanel workspaceId={WS} />
        <StickySaveBar />
      </UnsavedChangesProvider>
    );

    const lookupInput = await screen.findByLabelText(/Mã khách hàng/);
    const lookupBtn = screen.getByRole("button", { name: /Tra cứu hồ sơ/ });
    expect(lookupBtn).toBeDisabled();

    fireEvent.change(lookupInput, { target: { value: "  0912345678  " } });
    expect(lookupBtn).toBeEnabled();
    // Typing in profile lookup must not mark business settings form dirty
    expect(screen.getByRole("button", { name: "Lưu cấu hình" })).toBeDisabled();
    expect(screen.queryByRole("region", { name: "Thao tác lưu cấu hình" })).not.toBeInTheDocument();

    fireEvent.click(lookupBtn);

    await waitFor(() => {
      expect(getProfileSpy).toHaveBeenCalledWith(WS, "0912345678");
    });
    expect(await screen.findByText("Nguyễn Minh Anh")).toBeInTheDocument();
    expect(screen.getByText("Giỏ hoa khai trương")).toBeInTheDocument();
    expect(screen.getByText("TCK-MM-200")).toBeInTheDocument();

    // Two-step erasure confirmation
    fireEvent.click(screen.getByRole("button", { name: "Xóa hồ sơ" }));
    expect(deleteProfileSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Xác nhận xóa hồ sơ" }));
    await waitFor(() => {
      expect(deleteProfileSpy).toHaveBeenCalledWith(WS, "0912345678");
    });
    expect(await screen.findAllByText(deleteMessage)).toHaveLength(2);
  });
});
