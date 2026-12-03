"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import { portalConfigService } from "@/services/portalConfigService";
import { ConnectionCheck, FanpageView, MessengerSend } from "@/types/portalConfig";
import { Field, LoadingRow, Notice, Panel, StatusPill, copyText, formatDateTime, inputClass } from "./shared";

function CheckList({ checks }: { checks: ConnectionCheck[] }) {
  return (
    <ul className="space-y-2">
      {checks.map((c) => (
        <li key={c.key} className="flex items-start gap-3 text-sm">
          <StatusPill state={c.ok ? "ok" : "fail"} />
          <div>
            <div className="font-medium">{c.label}</div>
            {c.detail && <div className="text-xs text-zinc-500 break-all">{c.detail}</div>}
          </div>
        </li>
      ))}
    </ul>
  );
}

const SEND_KIND_LABEL: Record<string, string> = {
  greeting: "Lời chào (thông báo AI)",
  reply: "Trả lời",
  review_reply: "Trả lời sau khi nhân viên duyệt",
  ticket_update: "Cập nhật ticket",
  notice: "Thông báo hệ thống",
  manual: "Gửi thử (script)",
};

const SEND_STATUS: Record<MessengerSend["status"], { state: "ok" | "fail" | "warn"; label: string }> = {
  sent: { state: "ok", label: "Đã gửi" },
  blocked: { state: "warn", label: "Bị chặn" },
  failed: { state: "fail", label: "Lỗi" },
};

function SendList({ sends }: { sends: MessengerSend[] }) {
  return (
    <ul className="space-y-2">
      {sends.map((s, i) => (
        <li key={`${s.at}-${i}`} className="flex items-start gap-3 text-sm">
          <StatusPill state={SEND_STATUS[s.status]?.state ?? "na"} label={SEND_STATUS[s.status]?.label ?? s.status} />
          <div className="min-w-0">
            <div className="font-medium">
              {SEND_KIND_LABEL[s.kind] ?? s.kind} → khách {s.recipient}
              <span className="ml-2 text-xs font-normal text-zinc-500">{formatDateTime(s.at)}</span>
            </div>
            {(s.reason || s.run_id) && (
              <div className="text-xs text-zinc-500 break-all">
                {s.reason && <code className="mr-2">{s.reason}</code>}
                {s.detail}
                {s.run_id && <span className="ml-2">run <code>{s.run_id}</code></span>}
              </div>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}

function Step({ n, title, children }: { n: number; title: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-4">
      <div className="w-7 h-7 shrink-0 rounded-full bg-blue-600 text-white text-xs font-bold flex items-center justify-center">{n}</div>
      <div className="flex-1 min-w-0 pb-6 border-b border-zinc-200 dark:border-zinc-800 last:border-0">
        <h3 className="text-sm font-bold mb-3">{title}</h3>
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
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ kind: "success" | "error" | "info"; text: string } | null>(null);
  const [selfTest, setSelfTest] = useState<ConnectionCheck | null>(null);
  const [checks, setChecks] = useState<{ ok: boolean; at: string; list: ConnectionCheck[] } | null>(null);

  const apply = useCallback((v: FanpageView) => {
    setView(v);
    setPageId(v.page_id ?? "");
    setPageName(v.page_name ?? "");
    setChecks(v.last_check_at ? { ok: Boolean(v.last_check_ok), at: v.last_check_at, list: v.last_checks } : null);
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setNotice(null);
    setSelfTest(null);
    portalConfigService
      .getFanpage(workspaceId)
      .then((v) => !cancelled && apply(v))
      .catch((e: unknown) => !cancelled && setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) }))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [workspaceId, apply]);

  if (loading) return <LoadingRow />;
  if (!view) return notice ? <Notice kind="error">{notice.text}</Notice> : null;

  const run = async (name: string, fn: () => Promise<void>) => {
    setBusy(name);
    setNotice(null);
    try {
      await fn();
    } catch (e: unknown) {
      setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(null);
    }
  };

  const pageIdError = pageId && ![...pageId].every((ch) => ch >= "0" && ch <= "9") ? "Page ID chỉ gồm chữ số" : null;

  const save = () =>
    run("save", async () => {
      const v = await portalConfigService.saveFanpage(workspaceId, {
        page_id: pageId.trim(),
        page_name: pageName.trim() || null,
        page_access_token: token.trim() || null,
      });
      setToken(""); // never keep the token in the page after sending it
      apply(v);
      setNotice({ kind: "success", text: "Đã lưu. Token được mã hoá phía server và không bao giờ gửi lại trình duyệt." });
    });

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

  const refresh = () => run("refresh", async () => apply(await portalConfigService.getFanpage(workspaceId)));

  return (
    <Panel
      code="S9"
      title="Kết nối Fanpage (Messenger)"
      description={
        <>
          Chỉ dùng fanpage và tài khoản thử nghiệm của nhóm; Meta App để ở chế độ development (de_tai_03 §1.5.2). Page access token
          chỉ đi một chiều trình duyệt → server, được mã hoá khi lưu và không xuất hiện trong phản hồi API, log hay trace.
          Hướng dẫn tạo fanpage thử nghiệm + Meta App: <code>docs/MESSENGER_SETUP.md</code>.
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
            <input className={inputClass} value={pageId} inputMode="numeric" onChange={(e) => setPageId(e.target.value.trim())} />
          </Field>
          <Field label="Tên fanpage (tuỳ chọn)">
            <input className={inputClass} value={pageName} maxLength={100} onChange={(e) => setPageName(e.target.value)} />
          </Field>
          <Field
            label="Page access token"
            hint={
              view.token_saved
                ? `🔒 Đã lưu token (mã hoá) lúc ${formatDateTime(view.token_updated_at)}. Để trống = giữ token cũ.`
                : "Lấy ở Meta App → Messenger → Generate token, hoặc Graph API Explorer (Page token)."
            }
          >
            <input
              className={inputClass}
              type="password"
              autoComplete="off"
              spellCheck={false}
              placeholder={view.token_saved ? "•••••••• (đã lưu)" : "EAAG..."}
              value={token}
              onChange={(e) => setToken(e.target.value)}
            />
          </Field>
        </div>
        <div className="mt-3 flex gap-2">
          <Button onClick={save} disabled={busy !== null || !pageId || Boolean(pageIdError) || (!view.token_saved && !token.trim())}>
            {busy === "save" ? "Đang lưu..." : "💾 Lưu fanpage"}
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
              <div className="flex gap-2">
                <input className={`${inputClass} font-mono text-xs`} readOnly value={view.callback_url ?? `<PUBLIC_BASE_URL>${view.callback_path}`} />
                <Button
                  variant="outline"
                  size="sm"
                  disabled={!view.callback_url}
                  onClick={async () => view.callback_url && (await copyText(view.callback_url))}
                >
                  Copy
                </Button>
              </div>
            </Field>
            {!view.callback_url && (
              <Notice kind="info">
                Backend chưa có địa chỉ công khai. Chạy tunnel (vd. <code>cloudflared tunnel --url http://localhost:8000</code>) rồi đặt
                <code> PUBLIC_BASE_URL</code> trong <code>.env</code> và khởi động lại backend.
              </Notice>
            )}
            <div className="text-xs text-zinc-500">
              Verify token: giá trị <code>MESSENGER_VERIFY_TOKEN</code> trong <code>.env</code> của backend (không hiển thị ở đây).
            </div>
          </div>
          <ul className="space-y-2">
            <li className="flex items-center gap-2">
              <StatusPill state={view.verify_token_configured ? "ok" : "fail"} label={view.verify_token_configured ? "Có" : "Thiếu"} />
              <span>MESSENGER_VERIFY_TOKEN</span>
            </li>
            <li className="flex items-center gap-2">
              <StatusPill state={view.app_secret_configured ? "ok" : "fail"} label={view.app_secret_configured ? "Có" : "Thiếu"} />
              <span>MESSENGER_APP_SECRET (xác minh chữ ký X-Hub-Signature-256)</span>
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
            {busy === "selftest" ? "Đang thử..." : "🌐 Thử đường dẫn webhook"}
          </Button>
          <Button variant="outline" onClick={subscribe} disabled={busy !== null || !view.token_saved}>
            {busy === "subscribe" ? "Đang đăng ký..." : "📨 Đăng ký nhận tin nhắn"}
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
            {busy === "check" ? "Đang kiểm tra..." : "🔌 Kiểm tra kết nối"}
          </Button>
          {checks && <span className="text-xs text-zinc-500">Lần kiểm tra gần nhất: {formatDateTime(checks.at)}</span>}
        </div>
        {checks && (
          <div
            className={`rounded-xl border p-4 ${
              checks.ok
                ? "border-emerald-300 dark:border-emerald-800 bg-emerald-50/60 dark:bg-emerald-950/30"
                : "border-red-300 dark:border-red-900 bg-red-50/60 dark:bg-red-950/30"
            }`}
          >
            <div className="text-sm font-bold mb-3">
              {checks.ok ? "✓ Kết nối hoạt động: tin nhắn từ fanpage sẽ tới backend" : "✕ Chưa kết nối được: xem mục không đạt bên dưới"}
            </div>
            <CheckList checks={checks.list} />
          </div>
        )}
      </Step>

      <Step n={4} title="Tin nhắn thật trên fanpage">
        <div className="flex flex-wrap items-center gap-3 mb-3 text-sm">
          <span>
            Tin khách gần nhất:{" "}
            <b>{view.last_message_at ? formatDateTime(view.last_message_at) : "chưa nhận tin nào"}</b>
          </span>
          <Button variant="outline" size="sm" onClick={refresh} disabled={busy !== null}>
            {busy === "refresh" ? "Đang tải..." : "↻ Làm mới"}
          </Button>
        </div>
        <div className="text-xs text-zinc-500 mb-3">
          Nhắn vào fanpage bằng tài khoản có vai trò trong Meta App (chế độ development). Trợ lý chỉ được nhắn trong 24 giờ kể từ
          tin cuối của khách; ngoài cửa sổ đó tin bị chặn, không gọi Meta, và ghi lý do <code>OUTSIDE_24H_WINDOW</code>.
        </div>
        {view.recent_sends.length > 0 ? (
          <SendList sends={view.recent_sends} />
        ) : (
          <div className="text-xs text-zinc-500">Chưa gửi tin nào qua Messenger.</div>
        )}
      </Step>
    </Panel>
  );
}
