import React, { useState } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { portalConfigService } from "@/services/portalConfigService";
import { BusinessApiCheckResult, BusinessApiView, GenericToolStatus } from "@/types/portalConfig";
import { BusinessApiCard } from "./BusinessApiCard";

const WS = "ws-test";

const tool = (name: string, label: string, patch: Partial<GenericToolStatus> = {}): GenericToolStatus => ({
  name,
  label,
  endpoint: `POST /${name}`,
  capability: "order",
  description: `Mô tả ${label}`,
  write: false,
  enabled: true,
  reason: null,
  reason_text: null,
  ...patch,
});

const off = (reason: GenericToolStatus["reason"], reason_text: string) => ({ enabled: false, reason, reason_text });

const view = (generic_tools: GenericToolStatus[], patch: Partial<BusinessApiView> = {}): BusinessApiView => ({
  connected: true,
  business_api_url: "https://api.example.com",
  token_saved: true,
  meta_synced: true,
  api_profile: { name: "Mộc Miên", industry: "Hoa tươi", timezone: "Asia/Ho_Chi_Minh" },
  capabilities: null,
  generic_tools,
  ...patch,
});

/** Keeps the view in state like BusinessConfigPanel does, so updates after a check re-render the card. */
function Harness({ initial, onSynced }: { initial: BusinessApiView; onSynced: () => Promise<void> }) {
  const [v, setV] = useState<BusinessApiView>(initial);
  return <BusinessApiCard workspaceId={WS} view={v} onViewChange={setV} onSynced={onSynced} />;
}

function row(name: string) {
  const el = document.querySelector(`[data-tool="${name}"]`);
  if (!el) throw new Error(`no row for ${name}`);
  return within(el as HTMLElement);
}

describe("BusinessApiCard — generic tools", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("lists every generic tool with Vietnamese labels and folds endpoints into Chi tiết kỹ thuật", () => {
    const tools = [
      tool("get_order", "Tra cứu đơn"),
      tool("create_booking", "Đặt lịch", { capability: "booking", write: true }),
      tool("check_stock", "Kiểm tra tồn kho", {
        capability: "stock",
        ...off("not_declared", "/meta chưa khai báo nhóm stock (tồn kho)"),
      }),
    ];
    render(
      <BusinessApiCard
        workspaceId={WS}
        view={view(tools, {
          capabilities: {
            has_order: true,
            has_booking: true,
            has_stock: false,
            request_types: [],
            enabled_tools: ["get_order", "create_booking"],
            booking_extra_fields: [{ name: "party_size", label: "Số người", type: "int", required: true }],
          },
        })}
        onViewChange={() => {}}
        onSynced={async () => {}}
      />
    );

    expect(screen.getByText("Tính năng nghiệp vụ hỗ trợ")).toBeInTheDocument();
    expect(screen.queryByText("Generic tools (Contract v1.0)")).not.toBeInTheDocument();
    expect(screen.queryByText(/127\.0\.0\.1:8010/)).not.toBeInTheDocument();
    expect(screen.getByText("2/3 đang bật")).toBeInTheDocument();
    expect(row("get_order").getByText("Tra cứu đơn")).toBeInTheDocument();
    expect(row("get_order").getByText("Đang bật")).toBeInTheDocument();
    expect(row("get_order").queryByText("POST /get_order")).not.toBeInTheDocument();
    expect(row("create_booking").getByText(/chỉ chạy sau khi khách xác nhận/)).toBeInTheDocument();
    expect(row("check_stock").getByText("Chưa hỗ trợ")).toBeInTheDocument();
    expect(row("check_stock").getByText("/meta chưa khai báo nhóm stock (tồn kho)")).toBeInTheDocument();
    expect(screen.getByText(/gợi ý tạo ticket/)).toBeInTheDocument();
    expect(screen.queryByText(/party_size · int/)).not.toBeInTheDocument();

    // Expand Chi tiết kỹ thuật disclosures to reveal raw endpoints and schema types
    screen.getAllByRole("button", { name: /Chi tiết kỹ thuật/i }).forEach((btn) => fireEvent.click(btn));
    expect(screen.getByText("POST /get_order")).toBeInTheDocument();
    expect(screen.getByText(/party_size · int/)).toBeInTheDocument();
  });

  it("hides the unsupported note when every tool is on", () => {
    render(
      <BusinessApiCard
        workspaceId={WS}
        view={view([tool("get_order", "Tra cứu đơn")])}
        onViewChange={() => {}}
        onSynced={async () => {}}
      />
    );
    expect(screen.getByText("1/1 đang bật")).toBeInTheDocument();
    expect(screen.queryByText(/gợi ý tạo ticket/)).not.toBeInTheDocument();
  });

  it("refreshes the list right after “Kiểm tra & Đồng bộ”", async () => {
    const pending = [
      tool("get_order", "Tra cứu đơn", off("not_synced", "Đã lưu địa chỉ nhưng chưa đồng bộ /meta")),
      tool("list_products", "Danh mục & giá sản phẩm", {
        capability: "product",
        ...off("not_synced", "Đã lưu địa chỉ nhưng chưa đồng bộ /meta"),
      }),
    ];
    const synced = [tool("get_order", "Tra cứu đơn"), tool("list_products", "Danh mục & giá sản phẩm", { capability: "product" })];
    const result: BusinessApiCheckResult = {
      ok: true,
      checked_at: "2026-01-01T00:00:00+00:00",
      checks: [{ key: "contract_valid", label: "/meta đúng chuẩn hợp đồng v1", ok: true, detail: "" }],
      capabilities: null,
      api_profile: {},
      generic_tools: synced,
    };
    const check = vi.spyOn(portalConfigService, "checkBusinessApi").mockResolvedValue(result);
    vi.spyOn(portalConfigService, "getBusinessApi").mockResolvedValue(view(synced));
    const onSynced = vi.fn(async () => {});

    render(<Harness initial={view(pending, { meta_synced: false })} onSynced={onSynced} />);
    expect(screen.getByText("0/2 đang bật")).toBeInTheDocument();
    expect(row("list_products").getByText("Chưa hỗ trợ")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Kiểm tra & Đồng bộ/ }));

    await waitFor(() => expect(check).toHaveBeenCalledWith(WS));
    expect(await screen.findByText("2/2 đang bật")).toBeInTheDocument();
    expect(row("list_products").getByText("Đang bật")).toBeInTheDocument();
    expect(onSynced).toHaveBeenCalled();
  });

  it("falls back to FAQ & Ticket wording when the backend sends no tool list", () => {
    render(<BusinessApiCard workspaceId={WS} view={view([])} onViewChange={() => {}} onSynced={async () => {}} />);
    expect(screen.getByText(/Chưa bật tính năng nghiệp vụ/)).toBeInTheDocument();
  });

  it("opens ConfirmDialog before disconnecting Business API", async () => {
    const saveApi = vi
      .spyOn(portalConfigService, "saveBusinessApi")
      .mockResolvedValue(view([], { connected: false, business_api_url: null, token_saved: false }));
    const onSynced = vi.fn(async () => {});

    render(<Harness initial={view([tool("get_order", "Tra cứu đơn")])} onSynced={onSynced} />);

    fireEvent.click(screen.getByRole("button", { name: "Ngắt kết nối" }));
    expect(saveApi).not.toHaveBeenCalled();
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();

    const confirmButtons = screen.getAllByRole("button", { name: "Ngắt kết nối" });
    fireEvent.click(confirmButtons[confirmButtons.length - 1]);

    await waitFor(() =>
      expect(saveApi).toHaveBeenCalledWith(WS, { business_api_url: null, clear_token: true })
    );
  });
});
