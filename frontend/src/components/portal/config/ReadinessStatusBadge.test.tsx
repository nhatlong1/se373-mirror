import React from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  MessengerQueueStatus,
  ReadinessResponse,
  SseDeliveryWorkerStatus,
} from "@/types/portalConfig";
import {
  ReadinessStatusBadge,
  ReadinessStatusBanner,
  getWorkerAnomalies,
  useReadinessStatus,
} from "./ReadinessStatusBadge";

const HEALTHY_SSE: SseDeliveryWorkerStatus = {
  enqueued: 1240,
  flushed: 1236,
  dropped: 0,
  batches_flushed: 180,
  errors: 0,
  pending: 4,
  running: true,
};

const HEALTHY_MESSENGER: MessengerQueueStatus = {
  mode: "valkey",
  running: true,
  enqueued: 412,
  succeeded: 406,
  retried: 2,
  dead_lettered: 0,
  dropped: 0,
  pending: 6,
};

const BASE_OK: ReadinessResponse = {
  status: "ok",
  version: "1.4.2",
  timestamp: "2026-12-25T08:05:00Z",
  telemetry: {
    enabled: true,
    auth_verified: true,
    error_count: 0,
    last_error: null,
  },
};

function TestHarness({ fetchReadiness }: { fetchReadiness: () => Promise<ReadinessResponse> }) {
  const status = useReadinessStatus(fetchReadiness, 0);
  return (
    <div>
      <ReadinessStatusBadge status={status} />
      <ReadinessStatusBanner status={status} />
    </div>
  );
}

describe("getWorkerAnomalies", () => {
  it("returns no anomaly when readiness or worker snapshots are null/omitted", () => {
    expect(getWorkerAnomalies(null).hasAnomaly).toBe(false);
    expect(getWorkerAnomalies(BASE_OK).hasAnomaly).toBe(false);
    expect(
      getWorkerAnomalies({
        ...BASE_OK,
        sse_delivery_worker: null,
        messenger_queue: null,
      }).hasAnomaly
    ).toBe(false);
  });

  it("returns no anomaly for healthy running workers with zero error/drop/dead-letter counters", () => {
    const result = getWorkerAnomalies({
      ...BASE_OK,
      sse_delivery_worker: HEALTHY_SSE,
      messenger_queue: HEALTHY_MESSENGER,
    });
    expect(result.hasAnomaly).toBe(false);
    expect(result.summary).toBeNull();
  });

  it("flags stopped SSE worker, dropped items, and errors", () => {
    const result = getWorkerAnomalies({
      ...BASE_OK,
      sse_delivery_worker: { ...HEALTHY_SSE, running: false, errors: 2, dropped: 1 },
      messenger_queue: HEALTHY_MESSENGER,
    });
    expect(result.hasAnomaly).toBe(true);
    expect(result.sseIssues).toEqual(["đã dừng", "2 lỗi", "1 bị loại bỏ"]);
    expect(result.summary).toBe("SSE delivery worker: đã dừng, 2 lỗi, 1 bị loại bỏ");
  });

  it("flags stopped Messenger queue, dead_lettered, and dropped items", () => {
    const result = getWorkerAnomalies({
      ...BASE_OK,
      sse_delivery_worker: HEALTHY_SSE,
      messenger_queue: { ...HEALTHY_MESSENGER, running: false, dead_lettered: 3, dropped: 4 },
    });
    expect(result.hasAnomaly).toBe(true);
    expect(result.messengerIssues).toEqual(["đã dừng", "3 dead-letter", "4 bị loại bỏ"]);
    expect(result.summary).toBe("Hàng đợi Messenger: đã dừng, 3 dead-letter, 4 bị loại bỏ");
  });

  it("flags Messenger queue failed jobs when failed > 0", () => {
    const result = getWorkerAnomalies({
      ...BASE_OK,
      sse_delivery_worker: HEALTHY_SSE,
      messenger_queue: { ...HEALTHY_MESSENGER, failed: 3 },
    });
    expect(result.hasAnomaly).toBe(true);
    expect(result.messengerIssues).toEqual(["3 thất bại"]);
    expect(result.summary).toBe("Hàng đợi Messenger: 3 thất bại");
  });
});

describe("ReadinessStatusBadge & ReadinessStatusBanner worker stats", () => {
  it("keeps healthy worker payloads collapsed by default and renders both worker grids when expanded", async () => {
    const fetchReadiness = vi.fn().mockResolvedValue({
      ...BASE_OK,
      sse_delivery_worker: HEALTHY_SSE,
      messenger_queue: HEALTHY_MESSENGER,
    });

    render(<TestHarness fetchReadiness={fetchReadiness} />);

    const pill = await screen.findByRole("button", { name: /Trạng thái hệ thống: Sẵn sàng\./i });
    expect(pill).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();

    fireEvent.click(pill);

    expect(pill).toHaveAttribute("aria-expanded", "true");
    const banner = screen.getByRole("status");
    expect(within(banner).getByText("SSE delivery worker")).toBeInTheDocument();
    expect(within(banner).getByText("Hàng đợi Messenger")).toBeInTheDocument();
    expect(within(banner).getByText("Valkey")).toBeInTheDocument();
    expect(within(banner).getAllByText("Đang chạy")).toHaveLength(2);
    expect(within(banner).getByText("1.240")).toBeInTheDocument();
    expect(within(banner).getByText("1.236")).toBeInTheDocument();
    expect(within(banner).getByText("180")).toBeInTheDocument();
    expect(within(banner).getByText("412")).toBeInTheDocument();
    expect(within(banner).getByText("406")).toBeInTheDocument();
  });

  it("shows warning pill and automatic warning banner when status is ok but workers have anomalies", async () => {
    const fetchReadiness = vi.fn().mockResolvedValue({
      ...BASE_OK,
      sse_delivery_worker: { ...HEALTHY_SSE, dropped: 1, errors: 2 },
      messenger_queue: { ...HEALTHY_MESSENGER, dead_lettered: 3 },
    });

    render(<TestHarness fetchReadiness={fetchReadiness} />);

    const pill = await screen.findByRole("button", {
      name: /Trạng thái hệ thống: Cảnh báo worker\. SSE delivery worker: 2 lỗi, 1 bị loại bỏ · Hàng đợi Messenger: 3 dead-letter/i,
    });
    expect(pill).toHaveAttribute(
      "title",
      expect.stringContaining("SSE delivery worker: 2 lỗi, 1 bị loại bỏ · Hàng đợi Messenger: 3 dead-letter")
    );

    const banner = await screen.findByRole("status");
    expect(banner).toHaveTextContent("Cảnh báo worker nền");
    expect(banner).toHaveTextContent(
      "SSE delivery worker: 2 lỗi, 1 bị loại bỏ · Hàng đợi Messenger: 3 dead-letter"
    );
    expect(within(banner).queryByText("1.240")).not.toBeInTheDocument();

    fireEvent.click(pill);

    expect(within(banner).getByText("SSE delivery worker")).toBeInTheDocument();
    expect(within(banner).getByText("Hàng đợi Messenger")).toBeInTheDocument();
    expect(within(banner).getByText("1.240")).toBeInTheDocument();
    expect(within(banner).getByText("Valkey")).toBeInTheDocument();

    const closeBtn = within(banner).getByRole("button", { name: "Đóng thông báo" });
    fireEvent.click(closeBtn);
    expect(within(banner).queryByText("1.240")).not.toBeInTheDocument();
  });

  it("flags stopped worker with Đã dừng in expanded details when running is false", async () => {
    const fetchReadiness = vi.fn().mockResolvedValue({
      ...BASE_OK,
      sse_delivery_worker: { ...HEALTHY_SSE, running: false },
      messenger_queue: { ...HEALTHY_MESSENGER, mode: "in_process", dropped: 2 },
    });

    render(<TestHarness fetchReadiness={fetchReadiness} />);

    const pill = await screen.findByRole("button", { name: /Trạng thái hệ thống: Cảnh báo worker/i });
    const banner = await screen.findByRole("status");
    expect(banner).toHaveTextContent("SSE delivery worker: đã dừng · Hàng đợi Messenger: 2 bị loại bỏ");

    fireEvent.click(pill);
    expect(within(banner).getByText("Đã dừng")).toBeInTheDocument();
    expect(within(banner).getByText("In-process")).toBeInTheDocument();
  });

  it("appends worker summary line when status is degraded and worker anomalies also exist", async () => {
    const fetchReadiness = vi.fn().mockResolvedValue({
      ...BASE_OK,
      status: "degraded",
      telemetry: {
        enabled: true,
        auth_verified: false,
        error_count: 3,
        last_error: "export: TimeoutError",
      },
      sse_delivery_worker: { ...HEALTHY_SSE, errors: 4 },
      messenger_queue: HEALTHY_MESSENGER,
    });

    render(<TestHarness fetchReadiness={fetchReadiness} />);

    const banner = await screen.findByRole("status");
    expect(banner).toHaveTextContent("Hệ thống đang ở trạng thái suy giảm (Langfuse telemetry)");
    expect(banner).toHaveTextContent("Cảnh báo worker nền: SSE delivery worker: 4 lỗi");

    const pill = screen.getByRole("button", { name: /Trạng thái hệ thống: Hệ thống suy giảm/i });
    fireEvent.click(pill);
    expect(within(banner).getByText("SSE delivery worker")).toBeInTheDocument();
    expect(within(banner).getByText("Hàng đợi Messenger")).toBeInTheDocument();
  });

  it("omits worker subsections cleanly without false warnings when fields are null or omitted", async () => {
    const fetchReadiness = vi.fn().mockResolvedValue({
      ...BASE_OK,
      sse_delivery_worker: null,
      messenger_queue: null,
    });

    render(<TestHarness fetchReadiness={fetchReadiness} />);

    const pill = await screen.findByRole("button", { name: /Trạng thái hệ thống: Sẵn sàng/i });
    expect(screen.queryByRole("status")).not.toBeInTheDocument();

    fireEvent.click(pill);
    const banner = screen.getByRole("status");
    expect(within(banner).getByText("1.4.2")).toBeInTheDocument();
    expect(within(banner).queryByText("SSE delivery worker")).not.toBeInTheDocument();
    expect(within(banner).queryByText("Hàng đợi Messenger")).not.toBeInTheDocument();
    expect(within(banner).queryByText("Thành phần phụ thuộc")).not.toBeInTheDocument();
  });
});

describe("ReadinessStatusBadge & ReadinessStatusBanner unhealthy and dependency probes", () => {
  it("renders fail pill, automatic alert banner, dependency probe grid, and failed Messenger counter on unhealthy status", async () => {
    const fetchReadiness = vi.fn().mockResolvedValue({
      ...BASE_OK,
      status: "unhealthy",
      sse_delivery_worker: HEALTHY_SSE,
      messenger_queue: { ...HEALTHY_MESSENGER, failed: 3 },
      dependencies: {
        qdrant: { status: "unhealthy", latency_ms: 1502.4, error: "connection_timeout" },
        s3: { status: "ok", latency_ms: 18, error: null },
        valkey: { status: "degraded", latency_ms: 245, error: "high_latency" },
        sqlite: { status: "ok", latency_ms: null, error: null },
      },
    });

    render(<TestHarness fetchReadiness={fetchReadiness} />);

    const pill = await screen.findByRole("button", {
      name: /Trạng thái hệ thống: Hệ thống không sẵn sàng/i,
    });
    const alertBanner = await screen.findByRole("alert");
    expect(alertBanner).toHaveTextContent("Hệ thống chưa sẵn sàng (lỗi thành phần phụ thuộc)");
    expect(alertBanner).toHaveTextContent(
      "qdrant (không khả dụng: connection_timeout) · Hàng đợi Messenger: 3 thất bại"
    );
    expect(within(alertBanner).queryByText("Thành phần phụ thuộc")).not.toBeInTheDocument();

    fireEvent.click(pill);

    expect(within(alertBanner).getByText("Thành phần phụ thuộc")).toBeInTheDocument();
    expect(within(alertBanner).getByText("qdrant")).toBeInTheDocument();
    expect(within(alertBanner).getByText("connection_timeout")).toBeInTheDocument();
    expect(within(alertBanner).getByText("1.502 ms")).toBeInTheDocument();
    expect(within(alertBanner).getByText("Không khả dụng")).toBeInTheDocument();
    expect(within(alertBanner).getByText("valkey")).toBeInTheDocument();
    expect(within(alertBanner).getByText("high_latency")).toBeInTheDocument();
    expect(within(alertBanner).getByText("245 ms")).toBeInTheDocument();
    expect(within(alertBanner).getByText("Suy giảm")).toBeInTheDocument();
    expect(within(alertBanner).getByText("s3")).toBeInTheDocument();
    expect(within(alertBanner).getByText("18 ms")).toBeInTheDocument();
    expect(within(alertBanner).getByText("sqlite")).toBeInTheDocument();
    expect(within(alertBanner).getAllByText("Đạt")).toHaveLength(2);
    expect(alertBanner).not.toHaveTextContent(/null|NaN/i);

    expect(within(alertBanner).getByText("Thất bại")).toBeInTheDocument();
    expect(within(alertBanner).getByText("3")).toBeInTheDocument();
  });

  it("attributes degraded status to dependencies without blaming Langfuse when telemetry is healthy", async () => {
    const fetchReadiness = vi.fn().mockResolvedValue({
      ...BASE_OK,
      status: "degraded",
      dependencies: {
        valkey: { status: "degraded", latency_ms: 245, error: "high_latency" },
        sqlite: { status: "ok", latency_ms: 2, error: null },
      },
    });

    render(<TestHarness fetchReadiness={fetchReadiness} />);

    const banner = await screen.findByRole("status");
    expect(banner).toHaveTextContent("Hệ thống đang ở trạng thái suy giảm (thành phần phụ thuộc)");
    expect(banner).toHaveTextContent("valkey (suy giảm: high_latency)");
    expect(banner).not.toHaveTextContent("Langfuse telemetry");
    expect(banner).not.toHaveTextContent("Số lỗi telemetry:");

    const pill = screen.getByRole("button", { name: /Trạng thái hệ thống: Hệ thống suy giảm/i });
    fireEvent.click(pill);
    expect(within(banner).getByText("Thành phần phụ thuộc")).toBeInTheDocument();
    expect(within(banner).getByText("245 ms")).toBeInTheDocument();
  });

  it("omits dependency subsection when dependencies map is empty", async () => {
    const fetchReadiness = vi.fn().mockResolvedValue({
      ...BASE_OK,
      dependencies: {},
    });

    render(<TestHarness fetchReadiness={fetchReadiness} />);

    const pill = await screen.findByRole("button", { name: /Trạng thái hệ thống: Sẵn sàng/i });
    fireEvent.click(pill);
    const banner = screen.getByRole("status");
    expect(within(banner).queryByText("Thành phần phụ thuộc")).not.toBeInTheDocument();
  });

  it("shows worker warning pill and failed counter highlight when status is ok and messenger_queue.failed > 0", async () => {
    const fetchReadiness = vi.fn().mockResolvedValue({
      ...BASE_OK,
      messenger_queue: { ...HEALTHY_MESSENGER, failed: 5 },
    });

    render(<TestHarness fetchReadiness={fetchReadiness} />);

    const pill = await screen.findByRole("button", {
      name: /Trạng thái hệ thống: Cảnh báo worker\. Hàng đợi Messenger: 5 thất bại/i,
    });
    const banner = await screen.findByRole("status");
    expect(banner).toHaveTextContent("Hàng đợi Messenger: 5 thất bại");

    fireEvent.click(pill);
    expect(within(banner).getByText("Thất bại")).toBeInTheDocument();
    expect(within(banner).getByText("5")).toBeInTheDocument();
  });
});
