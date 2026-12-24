import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PortalApiError, portalConfigService } from "@/services/portalConfigService";
import { EvalRunDetail, EvalRunSummary } from "@/types/portalConfig";
import { EvalDashboard } from "./EvalDashboard";

const WS = "ws-fresh-tenant";

describe("EvalDashboard", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("shows a platform-admin notice and stops loading on HTTP 403", async () => {
    vi.spyOn(portalConfigService, "listEvalRuns").mockRejectedValue(
      new PortalApiError("Quyền truy cập bị từ chối", 403)
    );

    render(<EvalDashboard workspaceId={WS} />);

    await waitFor(() => {
      expect(screen.getByText(/chỉ dành cho quản trị viên nền tảng/i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/Đang tải/i)).not.toBeInTheDocument();
  });

  it("shows an error notice without an infinite loading row on non-403 failure", async () => {
    vi.spyOn(portalConfigService, "listEvalRuns").mockRejectedValue(
      new PortalApiError("Máy chủ gặp sự cố", 500)
    );

    render(<EvalDashboard workspaceId={WS} />);

    await waitFor(() => {
      expect(screen.getByText("Máy chủ gặp sự cố")).toBeInTheDocument();
    });
    expect(screen.queryByText(/Đang tải/i)).not.toBeInTheDocument();
  });

  it("renders eval runs and detail when authorized", async () => {
    const summary: EvalRunSummary = {
      tag: "baseline",
      stamp: "20261128_100000",
      started_at: "2026-11-28T10:00:00+07:00",
      mode: "offline",
      model: null,
      dataset_sha256: "abcdef0123456789",
      dataset_drift: false,
      suites: [{ uc: "uc03", title: "Tra cứu", status: "ok" }],
      passed: 1,
      failed: 0,
      not_measured: 0,
    };
    const detail: EvalRunDetail = {
      tag: "baseline",
      stamp: "20261128_100000",
      meta: { tag: "baseline", mode: "offline", model: null },
      suites: [
        {
          uc: "uc03",
          title: "Tra cứu",
          status: "ok",
          metrics: {},
          usage: { turns: 3 },
          notes: [],
          blocked_reason: "",
          checks: [
            {
              name: "Tool đúng",
              target: ">= 90%",
              value: 0.95,
              passed: true,
              result: "PASS",
              detail: "",
              source: "§3.5",
            },
          ],
          passed: 1,
          failed: 0,
          not_measured: 0,
        },
      ],
      dataset_checks: [],
    };

    vi.spyOn(portalConfigService, "listEvalRuns").mockResolvedValue([summary]);
    vi.spyOn(portalConfigService, "getEvalRun").mockResolvedValue(detail);

    render(<EvalDashboard workspaceId={WS} />);

    await waitFor(() => {
      expect(screen.getByText("Tra cứu")).toBeInTheDocument();
    });
    expect(screen.getByText("không dùng AI")).toBeInTheDocument();
  });
});
