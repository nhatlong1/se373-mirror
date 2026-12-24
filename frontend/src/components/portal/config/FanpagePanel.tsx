"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { LiveBanner } from "@/components/ui/LiveBanner";
import { portalConfigService } from "@/services/portalConfigService";
import { ConnectionCheck, FanpageView } from "@/types/portalConfig";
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

function Step({ n, title, children }: { n: number; title: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-4">
      <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-edgeHair bg-surface-subtle text-xs font-semibold text-ink-soft tabular-nums">{n}</div>
      <div className="flex-1 min-w-0 pb-6 border-b border-edgeHair last:border-0">
        <h3 className="text-sm font-semibold text-ink mb-3">{title}</h3>
        {children}
      </div>
    </div>
  );
}

export function FanpagePanel({ workspaceId }: { workspaceId: string }) {
  const [view, setView] = useState<FanpageView | null>(null);
  const [pageId, setPageId] = useState("");
  const [pageName, setPageName] = useState("");
  const [token, setToken] = useState("");
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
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

  const loadFanpage = useCallback(async () => {
    const reqId = ++reqSeqRef.current;
    setLoading(true);
    setNotice(null);
    setSelfTest(null);
    try {
      const v = await portalConfigService.getFanpage(workspaceId);
      if (reqId !== reqSeqRef.current) return;
      apply(v);
      setLoadError(null);
    } catch (e: unknown) {
      if (reqId !== reqSeqRef.current) return;
      setLoadError(e instanceof Error ? e.message : String(e));
    } finally {
      if (reqId === reqSeqRef.current) {
        setLoading(false);
      }
    }
  }, [workspaceId, apply]);

  useEffect(() => {
    setView(null);
    setLoadError(null);
    loadFanpage();
    return () => {
      reqSeqRef.current += 1;
    };
  }, [loadFanpage]);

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

  const disconnect = () => {
    if (!window.confirm("Gỡ kết nối fanpage? Token đã lưu sẽ bị xoá.")) return;
    run("disconnect", async () => {
      apply(await portalConfigService.disconnectFanpage(workspaceId));
      setToken("");
      setNotice({ kind: "info", text: "Đã gỡ kết nối fanpage." });
    });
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

  return (
    <Panel
      title="Kết nối Fanpage (Messenger)"
      description={
        <>
          Chỉ dùng fanpage và tài khoản thử nghiệm của nhóm. Token của fanpage được mã hoá khi lưu và không hiển thị lại cho trình duyệt.
          Hướng dẫn thiết lập Messenger có trong tài liệu kỹ thuật của hệ thống.
        </>
      }
      actions={
        checks ? (
          <StatusPill state={checks.ok ? "ok" : "fail"} label={checks.ok ? "Kết nối OK" : "Chưa kết nối được"} />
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

      <Step n={1} title="Thông tin fanpage thử nghiệm">
        <div className="grid md:grid-cols-3 gap-4">
          <Field label="Page ID" error={pageIdError} hint="Fanpage → Giới thiệu → Minh bạch trang, hoặc Graph API Explorer.">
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
            label="Page access token"
            hint={
              view.token_saved
                ? `🔒 Đã lưu token (mã hoá) lúc ${formatDateTime(view.token_updated_at)}. Để trống = giữ token cũ.`
                : "Lấy ở Meta App → Messenger → Generate token, hoặc Graph API Explorer (Page token)."
            }
          >
            {(controlProps) => (
              <input
                {...controlProps}
                className={inputClass}
                type="password"
                autoComplete="off"
                spellCheck={false}
                placeholder={view.token_saved ? "•••••••• (đã lưu)" : "EAAG..."}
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
            <Button variant="ghost" onClick={disconnect} disabled={busy !== null}>
              Gỡ kết nối
            </Button>
          )}
        </div>
      </Step>

      <Step n={2} title="Xác minh webhook">
        <div className="grid md:grid-cols-2 gap-4 text-sm">
          <div className="space-y-3">
            <Field label="Callback URL (dán vào Meta App → Messenger → Webhooks)">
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
                    Copy
                  </Button>
                </div>
              )}
            </Field>
            {!view.callback_url && (
              <Notice kind="info">
                Backend chưa có địa chỉ công khai. Hãy mở tunnel tới backend, cập nhật địa chỉ công khai trong cấu hình backend rồi khởi động lại.
              </Notice>
            )}
            <div className="text-xs text-ink-mute">
              Mã xác minh webhook đã được cấu hình trong backend (không hiển thị ở đây).
            </div>
          </div>
          <ul className="space-y-2">
            <li className="flex items-center gap-2">
              <StatusPill state={view.verify_token_configured ? "ok" : "fail"} label={view.verify_token_configured ? "Có" : "Thiếu"} />
              <span title="MESSENGER_VERIFY_TOKEN">Mã xác minh webhook</span>
            </li>
            <li className="flex items-center gap-2">
              <StatusPill state={view.app_secret_configured ? "ok" : "fail"} label={view.app_secret_configured ? "Có" : "Thiếu"} />
              <span title="MESSENGER_APP_SECRET">Khoá bảo mật ứng dụng (xác minh chữ ký webhook)</span>
            </li>
            <li className="flex items-center gap-2">
              <StatusPill state={view.webhook_verified_at ? "ok" : "na"} label={view.webhook_verified_at ? "Đã xác minh" : "Chưa"} />
              <span>
                Meta gọi xác minh webhook{view.webhook_verified_at ? ` lúc ${formatDateTime(view.webhook_verified_at)}` : ""}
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
            {busy === "selftest" ? "Đang thử..." : "Thử đường dẫn webhook"}
          </Button>
          <Button variant="outline" onClick={subscribe} disabled={busy !== null || !view.token_saved}>
            {busy === "subscribe" ? "Đang đăng ký..." : "Đăng ký nhận tin nhắn"}
          </Button>
        </div>
        {selfTest && (
          <div className="mt-3">
            <Notice kind={selfTest.ok ? "success" : "error"}>
              <b>{selfTest.label}:</b> {selfTest.detail}
              {selfTest.ok && " (bước tự thử, chưa phải xác minh của Meta)"}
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
              {checks.ok ? "✓ Kết nối hoạt động: tin nhắn từ fanpage sẽ tới backend" : "✕ Chưa kết nối được: xem mục không đạt bên dưới"}
            </div>
            <CheckList checks={checks.list} />
          </LiveBanner>
        )}
      </Step>
    </Panel>
  );
}
