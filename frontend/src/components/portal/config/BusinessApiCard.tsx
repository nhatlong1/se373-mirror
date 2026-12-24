"use client";

import React, { useCallback, useState } from "react";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { LiveBanner } from "@/components/ui/LiveBanner";
import { TechnicalDetailsDisclosure } from "@/components/ui/TechnicalDetailsDisclosure";
import { getApiToolStateLabel } from "@/config/portalLabels";
import { portalConfigService } from "@/services/portalConfigService";
import { BusinessApiView, ConnectionCheck, GenericToolStatus } from "@/types/portalConfig";
import { ErrorRetryState, Field, FieldGroup, Notice, Panel, StatusPill, formatDateTime, inputClass } from "./shared";
import { useUnsavedChangesGuard } from "./unsavedChanges";

const STATUS: Record<string, { state: "ok" | "fail" | "warn"; label: string }> = {
  refund: { state: "warn", label: "Hoàn tiền" },
  exchange: { state: "warn", label: "Đổi trả" },
  discount: { state: "warn", label: "Giảm giá" },
};

/**
 * Client-side pre-check of the Business API base URL (the backend re-validates):
 * empty = disconnect, otherwise an absolute `http(s)://` URL with a host, no
 * whitespace and no embedded credentials (`user:pass@`).
 */
export function baseUrlError(value: string): string | undefined {
  const raw = value.trim();
  if (!raw) return undefined;
  if (/\s/.test(raw)) return "Địa chỉ không được chứa khoảng trắng";
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return "Địa chỉ không hợp lệ, ví dụ https://api.example.com";
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") return "Chỉ nhận http:// hoặc https://";
  if (!url.hostname) return "Cần tên máy chủ, ví dụ api.example.com";
  if (url.username || url.password) return "Không được nhúng tài khoản/mật khẩu vào địa chỉ";
  return undefined;
}

function CheckList({ checks }: { checks: ConnectionCheck[] }) {
  return (
    <ul className="space-y-2">
      {checks.map((c) => (
        <li key={c.key} className="flex items-start gap-3 text-sm">
          <StatusPill state={c.ok ? "ok" : "fail"} />
          <div className="min-w-0">
            <div className="font-medium">{c.label}</div>
            {c.detail && <div className="break-all text-xs text-ink-mute">{c.detail}</div>}
          </div>
        </li>
      ))}
    </ul>
  );
}

/**
 * Every generic tool of Business API Contract v1.0 with its state for this workspace. The list, labels and reasons
 * come from the backend (one source: the contract), so a new tool shows up here without a frontend change.
 */
export function GenericTools({ tools }: { tools: GenericToolStatus[] }) {
  const on = tools.filter((t) => t.enabled).length;
  return (
    <div>
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <span className="font-semibold text-ink">Tính năng nghiệp vụ hỗ trợ</span>
        <span className="text-ink-mute">
          {on}/{tools.length} đang bật
        </span>
      </div>
      <ul className="grid gap-2 sm:grid-cols-2" aria-label="Danh sách tính năng nghiệp vụ">
        {tools.map((t) => (
          <li key={t.name} className="rounded-lg border border-edgeHair bg-surface px-2.5 py-2" data-tool={t.name}>
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="font-semibold text-ink">{t.label}</div>
              </div>
              <StatusPill state={t.enabled ? "ok" : "na"} label={getApiToolStateLabel(t.enabled)} />
            </div>
            <div className="mt-1 text-[11px] text-ink-mute">
              {t.description}
              {t.write && " · cập nhật dữ liệu, chỉ chạy sau khi khách xác nhận"}
            </div>
            {!t.enabled && t.reason_text && <div className="mt-0.5 text-[11px] text-ink-soft">{t.reason_text}</div>}
            <TechnicalDetailsDisclosure className="mt-1.5">
              <dl className="space-y-1">
                <div>
                  <dt className="text-ink-mute">Mã tính năng</dt>
                  <dd className="font-mono text-ink">{t.name}</dd>
                </div>
                <div>
                  <dt className="text-ink-mute">Đường dẫn API (Endpoint)</dt>
                  <dd className="break-all font-mono text-ink">{t.endpoint}</dd>
                </div>
              </dl>
            </TechnicalDetailsDisclosure>
          </li>
        ))}
      </ul>
      {on < tools.length && (
        <p className="mt-2 text-[11px] text-ink-mute">
          Với tính năng chưa hỗ trợ: khi khách hỏi tới, trợ lý sẽ báo tiệm chưa hỗ trợ qua kênh này và gợi ý tạo ticket để nhân viên
          liên hệ.
        </p>
      )}
    </div>
  );
}

function Capabilities({ view }: { view: BusinessApiView }) {
  const caps = view.capabilities;
  return (
    <div className="space-y-3">
      <div className="font-semibold text-ink">Thông tin từ API nghiệp vụ (chỉ đọc)</div>
      <p className="text-ink-mute">Trợ lý lấy chi nhánh, ngành và múi giờ từ thông tin doanh nghiệp.</p>
      <dl className="space-y-1">
        <div><dt className="inline text-ink-mute">Tên: </dt><dd className="inline text-ink">{view.api_profile?.name || "—"}</dd></div>
        <div><dt className="inline text-ink-mute">Ngành: </dt><dd className="inline text-ink">{view.api_profile?.industry || "—"}</dd></div>
        <div><dt className="inline text-ink-mute">Múi giờ: </dt><dd className="inline text-ink">{view.api_profile?.timezone || "—"}</dd></div>
      </dl>
      {view.api_profile?.locations && view.api_profile.locations.length > 0 && (
        <ul className="list-disc space-y-1 pl-4 text-ink-soft">
          {view.api_profile.locations.map((loc) => (
            <li key={loc.id}>
              <span className="font-semibold text-ink">{loc.name}</span>: {loc.address}
            </li>
          ))}
        </ul>
      )}

      {caps && caps.request_types.length > 0 && (
        <div className="border-t border-edgeHair pt-3 flex flex-wrap items-center gap-1.5">
          <span className="text-ink-mute">Loại yêu cầu:</span>
          {caps.request_types.map((rt) => (
            <StatusPill key={rt} state={STATUS[rt]?.state ?? "na"} label={STATUS[rt]?.label ?? rt} />
          ))}
        </div>
      )}

      {caps && caps.booking_extra_fields.length > 0 && (
        <div className="border-t border-edgeHair pt-3">
          <div className="mb-1.5 font-semibold text-ink">Thông tin thêm khi đặt lịch</div>
          <p className="mb-2 text-ink-mute">
            Trợ lý sẽ hỏi khách các thông tin dưới đây trước khi xác nhận đặt lịch.
          </p>
          <ul className="space-y-2">
            {caps.booking_extra_fields.map((f) => (
              <li key={f.name} className="rounded-lg border border-edgeHair bg-surface px-2.5 py-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-semibold text-ink">{f.label}</span>
                  {f.required && <StatusPill state="warn" label="Bắt buộc" />}
                </div>
                {f.choices && f.choices.length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1">
                    {f.choices.map((c) => (
                      <span key={c} className="rounded border border-edgeHair px-1.5 py-0.5 text-[10px] text-ink-soft">
                        {c}
                      </span>
                    ))}
                  </div>
                )}
                {f.description && <div className="mt-1 text-[11px] text-ink-mute">{f.description}</div>}
                <TechnicalDetailsDisclosure className="mt-1.5">
                  <div className="font-mono text-ink">
                    {f.name} · {f.type}
                  </div>
                </TechnicalDetailsDisclosure>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

export function BusinessApiCard({
  workspaceId,
  view,
  loadError = null,
  retryingLoad = false,
  onRetryLoad,
  onViewChange,
  onSynced,
}: {
  workspaceId: string;
  view: BusinessApiView | null;
  loadError?: string | null;
  retryingLoad?: boolean;
  onRetryLoad?: () => void;
  onViewChange: (v: BusinessApiView) => void;
  /** Asks the parent to re-fetch the business config after a successful `/meta` sync. */
  onSynced: () => Promise<void>;
}) {
  const syncedUrl = view?.business_api_url ?? "";
  const [prevSyncedUrl, setPrevSyncedUrl] = useState(syncedUrl);
  const [url, setUrl] = useState(syncedUrl);
  if (syncedUrl !== prevSyncedUrl) {
    setPrevSyncedUrl(syncedUrl);
    setUrl(syncedUrl);
  }
  const [token, setToken] = useState("");
  const [clearToken, setClearToken] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirmDisconnectOpen, setConfirmDisconnectOpen] = useState(false);
  const [notice, setNotice] = useState<{ kind: "success" | "error" | "info"; text: string } | null>(null);
  const [checks, setChecks] = useState<{ ok: boolean; at: string; list: ConnectionCheck[] } | null>(null);

  const tokenSaved = view?.token_saved === true;
  const savedUrl = view?.business_api_url ?? "";
  const urlErr = baseUrlError(url);
  const dirty = url !== savedUrl || token.length > 0 || clearToken;

  const run = useCallback(async (name: string, fn: () => Promise<void>): Promise<boolean> => {
    setBusy(name);
    setNotice(null);
    try {
      await fn();
      return true;
    } catch (e: unknown) {
      setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) });
      return false;
    } finally {
      setBusy(null);
    }
  }, []);

  const save = useCallback(async (): Promise<boolean> => {
    if (urlErr) return false;
    return run("save", async () => {
      const trimmed = url.trim();
      const saved = await portalConfigService.saveBusinessApi(workspaceId, {
        business_api_url: trimmed || null,
        business_api_token: token.trim() || null,
        clear_token: clearToken,
      });
      // Never keep a plain-text secret in the page after it was sent.
      setToken("");
      setClearToken(false);
      setUrl(saved.business_api_url ?? "");
      onViewChange(saved);
      setNotice({
        kind: "success",
        text: saved.connected
          ? "Đã lưu kết nối. Bấm “Kiểm tra & Đồng bộ” để nạp danh mục tính năng nghiệp vụ."
          : "Đã xoá địa chỉ Business API — trợ lý quay lại dùng FAQ & Ticket.",
      });
    });
  }, [clearToken, onViewChange, run, token, url, urlErr, workspaceId]);

  const reset = useCallback(() => {
    setUrl(savedUrl);
    setToken("");
    setClearToken(false);
    setNotice(null);
  }, [savedUrl]);

  useUnsavedChangesGuard("business-api", {
    dirty,
    isValid: !urlErr,
    saving: busy === "save",
    save,
    reset,
  });

  const check = () =>
    run("check", async () => {
      const r = await portalConfigService.checkBusinessApi(workspaceId);
      setChecks({ ok: r.ok, at: r.checked_at, list: r.checks });
      // Show the check outcome at once; drop the stale tool list when the sync failed.
      if (view) {
        onViewChange({ ...view, capabilities: r.capabilities, api_profile: r.api_profile, generic_tools: r.generic_tools ?? [] });
      }
      if (r.ok) {
        // Refresh both panels so the read-only card updates without a reload.
        const [v] = await Promise.all([portalConfigService.getBusinessApi(workspaceId), onSynced()]);
        onViewChange(v);
        setNotice({ kind: "success", text: "Đã đồng bộ thành công: danh mục nghiệp vụ và trạng thái tính năng đã được cập nhật." });
      } else {
        setNotice({ kind: "error", text: "Chưa đồng bộ được cấu hình API: xem các mục không đạt bên dưới." });
      }
    });

  const performDisconnect = async () => {
    await run("disconnect", async () => {
      const saved = await portalConfigService.saveBusinessApi(workspaceId, {
        business_api_url: null,
        clear_token: true,
      });
      setUrl("");
      setToken("");
      setClearToken(false);
      setChecks(null);
      onViewChange(saved);
      await onSynced();
      setNotice({ kind: "info", text: "Đã ngắt kết nối Business API. Trợ lý vẫn trả lời FAQ và tạo Ticket bình thường." });
    });
    setConfirmDisconnectOpen(false);
  };

  return (
    <Panel
      title="Kết nối hệ thống nghiệp vụ (Business API)"
      description={
        <>
          Kết nối hệ thống nghiệp vụ của doanh nghiệp để trợ lý tra đơn, đặt lịch, kiểm tra tồn kho và báo giá sản phẩm.
          Khoá API chỉ gửi một lần, được mã hoá trên máy chủ và không bao giờ hiển thị lại trên trình duyệt.
        </>
      }
      actions={
        loadError && !view ? (
          <StatusPill state="fail" label="Lỗi tải kết nối" />
        ) : view?.connected ? (
          <StatusPill state={view.meta_synced ? "ok" : "warn"} label={view.meta_synced ? "Đã kết nối" : "Chưa đồng bộ"} />
        ) : (
          <StatusPill state="na" label="Chưa kết nối" />
        )
      }
    >
      {loadError && !view ? (
        <ErrorRetryState
          title="Không thể tải cấu hình Business API"
          message={loadError}
          onRetry={onRetryLoad ?? (() => {})}
          retrying={retryingLoad}
        />
      ) : (
        <>
          {notice && (
            <div className="mb-4">
              <Notice kind={notice.kind} onClose={() => setNotice(null)}>
                {notice.text}
              </Notice>
            </div>
          )}

      {!view?.connected && (
        <div className="mb-4">
          <Notice kind="info">
            FAQ và Ticket đã hoạt động ngay, không cần Business API. Chỉ khi nối Business API, trợ lý mới tra được đơn hàng, đặt/dời/huỷ
            lịch hẹn và kiểm tra tồn kho theo dữ liệu thật của doanh nghiệp.
          </Notice>
        </div>
      )}

      <div className="grid gap-4 md:grid-cols-2">
        <Field label="Base URL của Business API" error={urlErr} hint="Để trống nếu chưa sử dụng Business API. Ví dụ: https://api.example.com">
          {(controlProps) => (
            <input
              {...controlProps}
              className={inputClass}
              placeholder="https://api.example.com"
              value={url}
              maxLength={500}
              spellCheck={false}
              onChange={(e) => setUrl(e.target.value)}
            />
          )}
        </Field>
        <FieldGroup
          label="API Key / Token"
          hint={
            tokenSaved
              ? "Để trống để giữ khoá cũ"
              : "Gửi một lần rồi mã hoá phía server; không bao giờ hiển thị lại."
          }
        >
          {({ describedBy }) => (
            <div className="space-y-2">
              <div className="flex items-center gap-2">
                <input
                  className={inputClass}
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  placeholder={tokenSaved ? "•••••••• (đã lưu)" : "Khoá API của doanh nghiệp"}
                  aria-label="API Key / Token"
                  aria-describedby={describedBy}
                  value={token}
                  onChange={(e) => setToken(e.target.value)}
                />
                {tokenSaved && <StatusPill state="ok" label="Đã lưu khoá" />}
              </div>
              {tokenSaved && (
                <label className="flex w-fit cursor-pointer items-center gap-2 text-[11px] text-ink-soft">
                  <input
                    type="checkbox"
                    className="accent-[color:var(--accent)]"
                    checked={clearToken}
                    onChange={(e) => setClearToken(e.target.checked)}
                  />
                  Xoá khoá đã lưu
                </label>
              )}
            </div>
          )}
        </FieldGroup>
      </div>

      <div className="mt-4 flex flex-wrap gap-2">
        <Button onClick={() => void save()} disabled={busy !== null || Boolean(urlErr) || !dirty}>
          {busy === "save" ? "Đang lưu..." : "Lưu kết nối"}
        </Button>
        <Button
          variant="outline"
          onClick={check}
          disabled={busy !== null || !view?.business_api_url || !view?.connected}
        >
          {busy === "check" ? "Đang kiểm tra..." : "Kiểm tra & Đồng bộ"}
        </Button>
        {view?.connected && (
          <Button variant="danger" onClick={() => setConfirmDisconnectOpen(true)} disabled={busy !== null}>
            {busy === "disconnect" ? "Đang ngắt..." : "Ngắt kết nối"}
          </Button>
        )}
      </div>

      <div className="mt-5 grid gap-5 lg:grid-cols-[1fr_320px]">
        <div className="min-w-0 space-y-4">
          {checks ? (
            <LiveBanner
              tone={checks.ok ? "success" : "error"}
              unstyled
              className={`rounded-lg border p-4 ${
                checks.ok ? "border-accent/25 bg-accent-soft" : "border-status-urgent/25 bg-status-urgent/[0.06]"
              }`}
            >
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-sm font-semibold text-ink">
                <span>{checks.ok ? "✓ Kết nối hợp lệ: danh mục nghiệp vụ đã được cập nhật" : "✕ Chưa đồng bộ được cấu hình API"}</span>
                <span className="text-xs font-normal text-ink-mute">Lúc {formatDateTime(checks.at)}</span>
              </div>
              <CheckList checks={checks.list} />
            </LiveBanner>
          ) : (
            <p className="text-xs text-ink-mute">
              Bấm “Kiểm tra &amp; Đồng bộ” sau khi lưu để xác minh kết nối, khoá API và cập nhật danh sách tính năng nghiệp vụ.
            </p>
          )}
          {view && (
            <div className="rounded-xl border border-edgeHair bg-surface-subtle p-4 text-xs">
              {view.generic_tools && view.generic_tools.length > 0 ? (
                <GenericTools tools={view.generic_tools} />
              ) : (
                <p className="text-ink-mute">Chưa bật tính năng nghiệp vụ — hiện chỉ hỗ trợ hỏi đáp (FAQ) và tạo Ticket</p>
              )}
            </div>
          )}
        </div>
        {view && (
          <aside className="h-fit space-y-2 rounded-xl border border-edgeHair bg-surface-subtle p-4 text-xs">
            <Capabilities view={view} />
          </aside>
        )}
      </div>
        </>
      )}

      <ConfirmDialog
        isOpen={confirmDisconnectOpen}
        title="Ngắt kết nối Business API?"
        description="Gỡ cấu hình Business API khỏi doanh nghiệp này."
        impact="Địa chỉ và khoá API đã lưu sẽ bị xoá. Trợ lý sẽ ngừng tra cứu đơn hàng, đặt lịch và tồn kho trực tiếp cho tới khi kết nối lại."
        confirmLabel="Ngắt kết nối"
        busy={busy === "disconnect"}
        busyLabel="Đang ngắt..."
        onConfirm={performDisconnect}
        onCancel={() => setConfirmDisconnectOpen(false)}
      />
    </Panel>
  );
}
