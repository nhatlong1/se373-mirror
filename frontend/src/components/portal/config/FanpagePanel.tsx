"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { LiveBanner } from "@/components/ui/LiveBanner";
import { TechnicalDetailsDisclosure } from "@/components/ui/TechnicalDetailsDisclosure";
import { getDeliveryKindLabel, getDeliveryStatusMeta, getSendReasonLabel } from "@/config/portalLabels";
import { portalConfigService } from "@/services/portalConfigService";
import { ConnectionCheck, FanpageView } from "@/types/portalConfig";
import { cn } from "@/utils";
import { ErrorRetryState, Field, LoadingRow, Notice, Panel, StatusPill, copyText, formatDateTime, inputClass } from "./shared";
import { useUnsavedChangesGuard } from "./unsavedChanges";

function CheckList({ checks }: { checks: ConnectionCheck[] }) {
  return (
    <ul className="space-y-2">
      {checks.map((c) => (
        <li key={c.key} className="flex items-start gap-3 text-sm">
          <StatusPill state={c.ok ? "ok" : "fail"} />
          <div>
            <div className="font-medium">{c.label}</div>
            {c.detail && <div className="text-xs text-ink-mute break-all">{c.detail}</div>}
          </div>
        </li>
      ))}
    </ul>
  );
}

function Step({
  n,
  title,
  action,
  children,
}: {
  n: number;
  title: string;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="flex gap-4">
      <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-edgeHair bg-surface-subtle text-xs font-semibold text-ink-soft tabular-nums">{n}</div>
      <div className="flex-1 min-w-0 pb-6 border-b border-edgeHair last:border-0">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-ink">{title}</h3>
          {action}
        </div>
        {children}
      </div>
    </div>
  );
}

export function FanpagePanel({
  workspaceId,
  onOpenTraceRun,
}: {
  workspaceId: string;
  onOpenTraceRun?: (runId: string) => void;
}) {
  const [view, setView] = useState<FanpageView | null>(null);
  const [pageId, setPageId] = useState("");
  const [pageName, setPageName] = useState("");
  const [token, setToken] = useState("");
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirmDisconnectOpen, setConfirmDisconnectOpen] = useState(false);
  const [notice, setNotice] = useState<{ kind: "success" | "error" | "info"; text: string } | null>(null);
  const [selfTest, setSelfTest] = useState<ConnectionCheck | null>(null);
  const [checks, setChecks] = useState<{ ok: boolean; at: string; list: ConnectionCheck[] } | null>(null);
  const reqSeqRef = useRef(0);

  const apply = useCallback((v: FanpageView) => {
    setView(v);
    setPageId(v.page_id ?? "");
    setPageName(v.page_name ?? "");
    setChecks(v.last_check_at ? { ok: Boolean(v.last_check_ok), at: v.last_check_at, list: v.last_checks } : null);
  }, []);

  const [prevWorkspaceId, setPrevWorkspaceId] = useState(workspaceId);
  if (prevWorkspaceId !== workspaceId) {
    setPrevWorkspaceId(workspaceId);
    setView(null);
    setLoadError(null);
    setNotice(null);
    setSelfTest(null);
    setLoading(true);
  }

  const fetchFanpage = useCallback(() => {
    const reqId = ++reqSeqRef.current;
    return portalConfigService
      .getFanpage(workspaceId)
      .then((v) => {
        if (reqId !== reqSeqRef.current) return;
        apply(v);
        setLoadError(null);
      })
      .catch((e: unknown) => {
        if (reqId !== reqSeqRef.current) return;
        setLoadError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (reqId === reqSeqRef.current) {
          setLoading(false);
        }
      });
  }, [workspaceId, apply]);

  const loadFanpage = useCallback(async () => {
    setLoading(true);
    setNotice(null);
    setSelfTest(null);
    await fetchFanpage();
  }, [fetchFanpage]);

  useEffect(() => {
    void fetchFanpage();
    return () => {
      reqSeqRef.current += 1;
    };
  }, [fetchFanpage]);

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

  const pageIdError = pageId && ![...pageId].every((ch) => ch >= "0" && ch <= "9") ? "Page ID chỉ gồm chữ số" : null;
  const dirty =
    view !== null &&
    (pageId !== (view.page_id ?? "") || pageName !== (view.page_name ?? "") || token.length > 0);
  const isValid =
    view !== null && Boolean(pageId) && !pageIdError && (view.token_saved || Boolean(token.trim()));

  const save = useCallback(async (): Promise<boolean> => {
    if (!view || !isValid) return false;
    return run("save", async () => {
      const v = await portalConfigService.saveFanpage(workspaceId, {
        page_id: pageId.trim(),
        page_name: pageName.trim() || null,
        page_access_token: token.trim() || null,
      });
      setToken(""); // never keep the token in the page after sending it
      apply(v);
      setNotice({ kind: "success", text: "Đã lưu. Token được mã hoá phía server và không bao giờ gửi lại trình duyệt." });
    });
  }, [apply, isValid, pageId, pageName, run, token, view, workspaceId]);

  const reset = useCallback(() => {
    if (!view) return;
    setPageId(view.page_id ?? "");
    setPageName(view.page_name ?? "");
    setToken("");
    setNotice(null);
  }, [view]);

  useUnsavedChangesGuard("fanpage", {
    dirty,
    isValid,
    saving: busy === "save",
    save,
    reset,
  });

  if (loading && !view && !loadError) return <LoadingRow />;
  if (!view) {
    return loadError ? (
      <ErrorRetryState
        title="Không thể tải cấu hình fanpage"
        message={loadError}
        onRetry={loadFanpage}
        retrying={loading}
      />
    ) : null;
  }

  const performDisconnect = async () => {
    await run("disconnect", async () => {
      apply(await portalConfigService.disconnectFanpage(workspaceId));
      setToken("");
      setNotice({ kind: "info", text: "Đã gỡ kết nối fanpage." });
    });
    setConfirmDisconnectOpen(false);
  };

  const check = () =>
    run("check", async () => {
      const r = await portalConfigService.checkFanpage(workspaceId);
      setChecks({ ok: r.ok, at: r.checked_at, list: r.checks });
      apply(await portalConfigService.getFanpage(workspaceId));
    });

  const subscribe = () =>
    run("subscribe", async () => {
      const r = await portalConfigService.subscribeFanpage(workspaceId);
      setChecks({ ok: r.ok, at: r.checked_at, list: r.checks });
      apply(await portalConfigService.getFanpage(workspaceId));
      setNotice(
        r.ok
          ? { kind: "success", text: "Đã đăng ký fanpage nhận sự kiện tin nhắn (messages, messaging_postbacks)." }
          : {
              kind: "info",
              text: "Meta đã nhận yêu cầu đăng ký, nhưng kiểm tra kết nối vẫn còn mục chưa đạt: xem chi tiết ở bước 3.",
            }
      );
    });

  const testWebhook = () => run("selftest", async () => setSelfTest(await portalConfigService.selfTestWebhook(workspaceId)));

  const refreshTelemetry = () =>
    run("refresh", async () => {
      const reqId = ++reqSeqRef.current;
      const v = await portalConfigService.getFanpage(workspaceId);
      if (reqId !== reqSeqRef.current) return;
      setView(v);
      setChecks(v.last_check_at ? { ok: Boolean(v.last_check_ok), at: v.last_check_at, list: v.last_checks } : null);
    });

  const recentSends = view.recent_sends.slice(0, 8);

  return (
    <Panel
      title="Kết nối Fanpage (Messenger)"
      description={
        <>
          Kết nối trang Facebook của cửa hàng để trợ lý tự động tiếp nhận và trả lời tin nhắn Messenger. Mã truy cập của trang
          được mã hoá khi lưu và không hiển thị lại trên trình duyệt.
        </>
      }
      actions={
        checks ? (
          <StatusPill state={checks.ok ? "ok" : "fail"} label={checks.ok ? "Đã kết nối" : "Chưa kết nối được"} />
        ) : (
          <StatusPill state="na" label="Chưa kiểm tra" />
        )
      }
    >
      {notice && (
        <div className="mb-4">
          <Notice kind={notice.kind} onClose={() => setNotice(null)}>
            {notice.text}
          </Notice>
        </div>
      )}

      <Step n={1} title="Thông tin Fanpage">
        <div className="grid md:grid-cols-3 gap-4">
          <Field label="Mã trang (Page ID)" error={pageIdError} hint="Mở Fanpage → Giới thiệu → Minh bạch trang để xem mã trang.">
            {(controlProps) => (
              <input
                {...controlProps}
                className={inputClass}
                value={pageId}
                inputMode="numeric"
                onChange={(e) => setPageId(e.target.value.trim())}
              />
            )}
          </Field>
          <Field label="Tên fanpage (tuỳ chọn)">
            {(controlProps) => (
              <input
                {...controlProps}
                className={inputClass}
                value={pageName}
                maxLength={100}
                onChange={(e) => setPageName(e.target.value)}
              />
            )}
          </Field>
          <Field
            label="Mã truy cập trang (Page token)"
            hint={
              view.token_saved
                ? `🔒 Đã lưu mã truy cập (mã hoá) lúc ${formatDateTime(view.token_updated_at)}. Để trống để giữ mã cũ.`
                : "Lấy mã truy cập trang trong phần cài đặt ứng dụng Meta (Messenger)."
            }
          >
            {(controlProps) => (
              <input
                {...controlProps}
                className={inputClass}
                type="password"
                autoComplete="off"
                spellCheck={false}
                placeholder={view.token_saved ? "•••••••• (đã lưu)" : "Dán mã truy cập trang"}
                value={token}
                onChange={(e) => setToken(e.target.value)}
              />
            )}
          </Field>
        </div>
        <div className="mt-3 flex gap-2">
          <Button onClick={() => void save()} disabled={busy !== null || !dirty || !isValid}>
            {busy === "save" ? "Đang lưu..." : "Lưu fanpage"}
          </Button>
          {view.connected && (
            <Button variant="ghost" onClick={() => setConfirmDisconnectOpen(true)} disabled={busy !== null}>
              Gỡ kết nối
            </Button>
          )}
        </div>
      </Step>

      <Step n={2} title="Xác minh kết nối nhận tin nhắn">
        <div className="grid md:grid-cols-2 gap-4 text-sm">
          <div className="space-y-3">
            <Field label="Địa chỉ nhận tin nhắn (dán vào cài đặt Webhook của ứng dụng Meta)">
              {(controlProps) => (
                <div className="flex gap-2">
                  <input
                    {...controlProps}
                    className={`${inputClass} text-xs`}
                    readOnly
                    value={view.callback_url ?? "Chưa có địa chỉ công khai"}
                  />
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={!view.callback_url}
                    onClick={async () => {
                      if (!view.callback_url) return;
                      setNotice(
                        (await copyText(view.callback_url))
                          ? { kind: "success", text: "Đã copy Callback URL." }
                          : { kind: "error", text: "Trình duyệt chặn copy, hãy bôi đen và copy thủ công." }
                      );
                    }}
                  >
                    Sao chép
                  </Button>
                </div>
              )}
            </Field>
            {!view.callback_url && (
              <Notice kind="info">
                Hệ thống chưa có địa chỉ công khai để nhận tin nhắn từ Facebook. Vui lòng liên hệ quản trị viên kỹ thuật để hoàn tất cấu hình máy chủ.
              </Notice>
            )}
            <div className="text-xs text-ink-mute">
              Mã xác minh kết nối đã được cấu hình sẵn trên hệ thống (không hiển thị tại đây).
            </div>
            <TechnicalDetailsDisclosure>
              <dl className="space-y-1.5">
                <div>
                  <dt className="text-ink-mute">Đường dẫn webhook (callback_path)</dt>
                  <dd className="break-all font-mono text-ink">{view.callback_path || "—"}</dd>
                </div>
                <div>
                  <dt className="text-ink-mute">Biến môi trường xác minh</dt>
                  <dd className="font-mono text-ink">MESSENGER_VERIFY_TOKEN, MESSENGER_APP_SECRET</dd>
                </div>
              </dl>
            </TechnicalDetailsDisclosure>
          </div>
          <ul className="space-y-2">
            <li className="flex items-center gap-2">
              <StatusPill state={view.verify_token_configured ? "ok" : "fail"} label={view.verify_token_configured ? "Có" : "Thiếu"} />
              <span>Mã xác minh webhook</span>
            </li>
            <li className="flex items-center gap-2">
              <StatusPill state={view.app_secret_configured ? "ok" : "fail"} label={view.app_secret_configured ? "Có" : "Thiếu"} />
              <span>Khoá bảo mật ứng dụng (xác minh chữ ký webhook)</span>
            </li>
            <li className="flex items-center gap-2">
              <StatusPill state={view.webhook_verified_at ? "ok" : "na"} label={view.webhook_verified_at ? "Đã xác minh" : "Chưa"} />
              <span>
                Meta gọi xác minh kết nối{view.webhook_verified_at ? ` lúc ${formatDateTime(view.webhook_verified_at)}` : ""}
              </span>
            </li>
            <li className="flex items-center gap-2">
              <StatusPill
                state={view.page_subscribed === null ? "na" : view.page_subscribed ? "ok" : "fail"}
                label={view.page_subscribed === null ? "Chưa rõ" : view.page_subscribed ? "Đã đăng ký" : "Chưa"}
              />
              <span>Fanpage đăng ký nhận sự kiện tin nhắn</span>
            </li>
          </ul>
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          <Button variant="outline" onClick={testWebhook} disabled={busy !== null}>
            {busy === "selftest" ? "Đang thử..." : "Thử đường dẫn kết nối"}
          </Button>
          <Button variant="outline" onClick={subscribe} disabled={busy !== null || !view.token_saved}>
            {busy === "subscribe" ? "Đang đăng ký..." : "Đăng ký nhận tin nhắn"}
          </Button>
        </div>
        {selfTest && (
          <div className="mt-3">
            <Notice kind={selfTest.ok ? "success" : "error"}>
              <b>{selfTest.label}:</b> {selfTest.detail}
              {selfTest.ok && " (bước tự kiểm tra, chưa phải xác minh từ Meta)"}
            </Notice>
          </div>
        )}
      </Step>

      <Step n={3} title="Kiểm tra kết nối">
        <div className="flex flex-wrap items-center gap-3 mb-4">
          <Button onClick={check} disabled={busy !== null || !view.connected}>
            {busy === "check" ? "Đang kiểm tra..." : "Kiểm tra kết nối"}
          </Button>
          {checks && <span className="text-xs text-ink-mute">Lần kiểm tra gần nhất: {formatDateTime(checks.at)}</span>}
        </div>
        {checks && (
          <LiveBanner
            tone={checks.ok ? "success" : "error"}
            unstyled
            className={`rounded-lg border p-4 ${
              checks.ok
                ? "border-accent/25 bg-accent-soft"
                : "border-status-urgent/25 bg-status-urgent/[0.06]"
            }`}
          >
            <div className="text-sm font-semibold mb-3 text-ink">
              {checks.ok ? "✓ Kết nối hoạt động: tin nhắn từ fanpage sẽ tới hệ thống" : "✕ Chưa kết nối được: xem mục không đạt bên dưới"}
            </div>
            <CheckList checks={checks.list} />
          </LiveBanner>
        )}
      </Step>

      <Step
        n={4}
        title="Hoạt động Messenger gần đây"
        action={
          <Button
            variant="outline"
            size="sm"
            onClick={refreshTelemetry}
            disabled={busy !== null}
            aria-busy={busy === "refresh" || undefined}
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", busy === "refresh" && "motion-safe:animate-spin")}
              strokeWidth={1.8}
              aria-hidden="true"
            />
            {busy === "refresh" ? "Đang làm mới..." : "Làm mới"}
          </Button>
        }
      >
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-edgeHair bg-surface-subtle/60 px-3.5 py-2 text-xs text-ink-soft">
          <span className="tabular-nums">
            Tin nhắn khách gần nhất:{" "}
            {view.last_message_at ? (
              <strong className="font-semibold text-ink">{formatDateTime(view.last_message_at)}</strong>
            ) : (
              <span className="text-ink-mute">Chưa có tin nhắn nào</span>
            )}
          </span>
          <span className="tabular-nums text-[11px] text-ink-mute">
            {recentSends.length > 0 ? `${recentSends.length} lượt gửi gần nhất` : "Chưa có lượt gửi"}
          </span>
        </div>

        {recentSends.length === 0 ? (
          <div className="rounded-lg border border-dashed border-edgeHair bg-surface-subtle/40 px-4 py-6 text-center text-xs text-ink-mute">
            Chưa có lượt gửi Messenger nào được ghi nhận. Khi trợ lý hoặc nhân viên gửi tin nhắn qua Fanpage, lịch sử sẽ hiển thị tại đây.
          </div>
        ) : (
          <ul className="space-y-2">
            {recentSends.map((send, idx) => {
              const statusMeta = getDeliveryStatusMeta(send.status);
              const kindLabel = getDeliveryKindLabel(send.kind);
              const reasonLabel = getSendReasonLabel(send.reason);
              const reasonBadgeClass =
                send.status === "failed"
                  ? "border-status-urgent/25 bg-status-urgent/10 text-status-urgent"
                  : send.status === "blocked"
                    ? "border-status-high/30 bg-status-high/10 text-status-high"
                    : "border-edgeHair bg-surface text-ink-soft";
              return (
                <li
                  key={`${send.at}-${send.recipient}-${idx}`}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-edgeHair bg-surface-subtle/50 px-3.5 py-2.5 text-xs motion-safe:transition-colors hover:bg-surface-subtle"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusPill state={statusMeta.state} label={statusMeta.label} />
                      <span className="font-semibold text-ink">{kindLabel}</span>
                      {reasonLabel && (
                        <span
                          className={cn(
                            "inline-flex items-center rounded border px-1.5 py-0.5 text-[11px] font-medium",
                            reasonBadgeClass
                          )}
                        >
                          {reasonLabel}
                        </span>
                      )}
                      {send.recipient && <span className="text-ink-mute">Khách {send.recipient}</span>}
                    </div>
                    {send.detail.trim() && <p className="break-words text-ink-soft">{send.detail}</p>}
                  </div>
                  <div className="flex shrink-0 items-center gap-3">
                    <span className="tabular-nums text-[11px] text-ink-mute">{formatDateTime(send.at)}</span>
                    {send.run_id && onOpenTraceRun && (
                      <Button variant="outline" size="sm" onClick={() => onOpenTraceRun(send.run_id!)}>
                        Xem trace →
                      </Button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </Step>

      <ConfirmDialog
        isOpen={confirmDisconnectOpen}
        title="Gỡ kết nối Fanpage?"
        description="Ngắt kết nối trang Facebook Messenger khỏi doanh nghiệp này."
        impact="Trợ lý sẽ ngừng nhận và trả lời tin nhắn Messenger tự động, đồng thời mã truy cập (token) đã lưu sẽ bị xoá."
        confirmLabel="Gỡ kết nối"
        busy={busy === "disconnect"}
        busyLabel="Đang gỡ..."
        onConfirm={performDisconnect}
        onCancel={() => setConfirmDisconnectOpen(false)}
      />
    </Panel>
  );
}
