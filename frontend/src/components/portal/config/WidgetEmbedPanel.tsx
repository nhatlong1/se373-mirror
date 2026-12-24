"use client";

import React, { useCallback, useEffect, useId, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { portalConfigService } from "@/services/portalConfigService";
import { WidgetConfigView } from "@/types/portalConfig";
import { ErrorRetryState, Field, LoadingRow, Notice, Panel, copyText, inputClass } from "./shared";
import { useUnsavedChangesGuard } from "./unsavedChanges";

const DOMAIN_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789.-";
const MAX_DOMAINS = 20;
const emptySubscribe = () => () => {};

/** Mirrors backend normalize_domain: drop scheme/path/port, lower case, host-name characters only. */
export function normalizeDomain(raw: string): { domain?: string; error?: string } {
  let d = raw.trim().toLowerCase();
  if (d.includes("://")) d = d.split("://")[1];
  d = d.split("/")[0].split("?")[0].split("#")[0].split(":")[0];
  if (!d) return { error: "Tên miền trống" };
  if ([...d].some((ch) => !DOMAIN_CHARS.includes(ch)))
    return { error: "Chỉ gồm a-z, số, dấu chấm, gạch ngang (không dùng *; subdomain được cho phép tự động)" };
  if (d.split(".").some((label) => !label || label.startsWith("-") || label.endsWith("-")))
    return { error: "Tên miền không hợp lệ" };
  return { domain: d };
}

export function WidgetEmbedPanel({ workspaceId }: { workspaceId: string }) {
  const [cfg, setCfg] = useState<WidgetConfigView | null>(null);
  const [domains, setDomains] = useState<string[]>([]);
  const [newDomain, setNewDomain] = useState("");
  const [domainError, setDomainError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmRotateOpen, setConfirmRotateOpen] = useState(false);
  const [testing, setTesting] = useState(false);
  const [notice, setNotice] = useState<{ kind: "success" | "error" | "info"; text: string } | null>(null);
  const origin = useSyncExternalStore(
    emptySubscribe,
    () => window.location.origin,
    () => ""
  );
  const [testDomain, setTestDomain] = useState("");
  const [testResult, setTestResult] = useState<{ allowed: boolean; detail: string } | null>(null);
  const domainInputId = useId();
  const domainErrorId = `${domainInputId}-error`;
  const reqSeqRef = useRef(0);

  const [prevWorkspaceId, setPrevWorkspaceId] = useState(workspaceId);
  if (prevWorkspaceId !== workspaceId) {
    setPrevWorkspaceId(workspaceId);
    setCfg(null);
    setLoadError(null);
    setNotice(null);
    setTestResult(null);
    setLoading(true);
  }

  const fetchWidget = useCallback(() => {
    const reqId = ++reqSeqRef.current;
    return portalConfigService
      .getWidget(workspaceId)
      .then((w) => {
        if (reqId !== reqSeqRef.current) return;
        setCfg(w);
        setDomains(w.allowed_domains);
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
  }, [workspaceId]);

  const loadWidget = useCallback(async () => {
    setLoading(true);
    setNotice(null);
    setTestResult(null);
    await fetchWidget();
  }, [fetchWidget]);

  useEffect(() => {
    void fetchWidget();
    return () => {
      reqSeqRef.current += 1;
    };
  }, [fetchWidget]);

  const snippet = useMemo(
    () =>
      cfg
        ? `<script src="${origin}/embed.js" data-workspace-id="${cfg.workspace_id}" data-public-key="${cfg.public_key}" async></script>`
        : "",
    [cfg, origin]
  );
  const dirty = cfg !== null && JSON.stringify(domains) !== JSON.stringify(cfg.allowed_domains);

  const saveDomains = useCallback(async (): Promise<boolean> => {
    if (!cfg) return false;
    setBusy(true);
    setNotice(null);
    try {
      const saved = await portalConfigService.saveWidget(workspaceId, domains);
      setCfg(saved);
      setDomains(saved.allowed_domains);
      setTestResult(null);
      setNotice({ kind: "success", text: "Đã lưu danh sách tên miền. Có hiệu lực ngay ở lần tải widget kế tiếp." });
      return true;
    } catch (e: unknown) {
      setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) });
      return false;
    } finally {
      setBusy(false);
    }
  }, [cfg, domains, workspaceId]);

  const reset = useCallback(() => {
    if (!cfg) return;
    setDomains(cfg.allowed_domains);
    setNewDomain("");
    setDomainError(null);
    setNotice(null);
  }, [cfg]);

  useUnsavedChangesGuard("widget-embed", {
    dirty,
    isValid: true,
    saving: busy,
    save: saveDomains,
    reset,
  });

  if (loading && !cfg && !loadError) return <LoadingRow />;
  if (!cfg) {
    return loadError ? (
      <ErrorRetryState
        title="Không thể tải cấu hình mã nhúng"
        message={loadError}
        onRetry={loadWidget}
        retrying={loading}
      />
    ) : null;
  }

  const addDomain = () => {
    const { domain, error } = normalizeDomain(newDomain);
    if (error || !domain) return setDomainError(error ?? "Tên miền không hợp lệ");
    if (domains.includes(domain)) return setDomainError("Tên miền đã có trong danh sách");
    if (domains.length >= MAX_DOMAINS) return setDomainError(`Tối đa ${MAX_DOMAINS} tên miền`);
    setDomains([...domains, domain]);
    setNewDomain("");
    setDomainError(null);
  };

  const performRotate = async () => {
    setBusy(true);
    setNotice(null);
    try {
      const saved = await portalConfigService.rotateKey(workspaceId);
      setCfg(saved);
      setNotice({ kind: "info", text: "Đã đổi mã công khai. Hãy copy mã nhúng mới và dán lại vào website." });
    } catch (e: unknown) {
      setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
      setConfirmRotateOpen(false);
    }
  };

  const runTest = async () => {
    if (testing) return;
    const { domain, error } = normalizeDomain(testDomain);
    if (error || !domain) return setTestResult({ allowed: false, detail: error ?? "Tên miền không hợp lệ" });
    setTesting(true);
    setTestResult(null);
    try {
      setTestResult(await portalConfigService.checkWidgetDomain(workspaceId, cfg.public_key, domain));
    } catch (e: unknown) {
      setTestResult({
        allowed: false,
        detail: e instanceof Error ? e.message : "Không thể kiểm tra tên miền. Vui lòng thử lại.",
      });
    } finally {
      setTesting(false);
    }
  };

  const previewUrl = `${origin}/widget?workspace_id=${encodeURIComponent(cfg.workspace_id)}&public_key=${encodeURIComponent(
    cfg.public_key
  )}&host_domain=localhost`;

  return (
    <div className="space-y-5">
      {notice && (
        <Notice kind={notice.kind} onClose={() => setNotice(null)}>
          {notice.text}
        </Notice>
      )}
      <Panel
        title="Mã nhúng widget"
        description="Dán đoạn mã này vào website (trong thẻ head hoặc ngay trước thẻ đóng body). Mã chỉ chứa thông tin công khai của doanh nghiệp, không có khoá bí mật."
        actions={
          <>
            <Button
              variant="outline"
              size="sm"
              onClick={async () =>
                setNotice(
                  (await copyText(snippet))
                    ? { kind: "success", text: "Đã copy mã nhúng." }
                    : { kind: "error", text: "Trình duyệt chặn copy, hãy bôi đen và copy thủ công." }
                )
              }
            >
              Copy mã nhúng
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setConfirmRotateOpen(true)} disabled={busy}>
              Đổi mã công khai
            </Button>
          </>
        }
      >
        <pre className="bizcare-scroll overflow-x-auto whitespace-pre-wrap break-all rounded-lg border border-edgeHair bg-surface-subtle p-4 font-mono text-xs text-ink">
          {snippet}
        </pre>
        <div className="mt-3 flex flex-wrap gap-4 text-xs text-ink-mute">
          <span>Mã công khai đã có trong đoạn mã nhúng bên trên.</span>
          <a href={previewUrl} target="_blank" rel="noreferrer" className="font-medium text-accent-ink hover:text-accent-hover hover:underline">
            Xem thử widget (tên miền localhost) ↗
          </a>
        </div>
      </Panel>

      <Panel
        title="Tên miền được phép nhúng"
        description="Widget chỉ hiển thị trên các tên miền dưới đây; tên miền con (ví dụ www.) được cho phép tự động. Danh sách trống = widget bị chặn ở mọi website."
        actions={
          <Button onClick={saveDomains} disabled={busy || !dirty}>
            {busy ? "Đang lưu..." : "Lưu danh sách"}
          </Button>
        }
      >
        <div className="grid lg:grid-cols-2 gap-6">
          <div>
            <label htmlFor={domainInputId} className="sr-only">
              Thêm tên miền được phép nhúng
            </label>
            <div className="flex gap-2">
              <input
                id={domainInputId}
                className={inputClass}
                placeholder="vd. tiemhoa-cuatoi.vn hoặc https://shop.vn/trang-chu"
                value={newDomain}
                aria-invalid={domainError ? true : undefined}
                aria-describedby={domainError ? domainErrorId : undefined}
                onChange={(e) => {
                  setNewDomain(e.target.value);
                  setDomainError(null);
                }}
                onKeyDown={(e) => e.key === "Enter" && addDomain()}
              />
              <Button variant="outline" onClick={addDomain}>
                + Thêm
              </Button>
            </div>
            {domainError && (
              <div id={domainErrorId} role="alert" className="text-[11px] text-status-urgent mt-1">
                {domainError}
              </div>
            )}
            <ul className="mt-3 divide-y divide-edgeHair border border-edgeHair rounded-lg">
              {domains.length === 0 && <li className="px-3 py-3 text-xs text-ink-mute">Chưa có tên miền nào.</li>}
              {domains.map((d) => (
                <li key={d} className="px-3 py-2 flex items-center justify-between text-sm">
                  <span className="font-mono text-ink">{d}</span>
                  <button
                    onClick={() => setDomains(domains.filter((x) => x !== d))}
                    className="cursor-pointer text-xs font-medium text-status-urgent hover:underline bizcare-focus focus-visible:rounded"
                    aria-label={`Bỏ ${d}`}
                  >
                    ✕ Bỏ
                  </button>
                </li>
              ))}
            </ul>
            {dirty && <div className="text-[11px] text-status-high mt-2">Có thay đổi chưa lưu.</div>}
          </div>
          <div className="rounded-lg border border-edgeHair p-4 bg-surface-subtle">
            <Field label="Kiểm tra một tên miền" hint="Chạy đúng phép kiểm tra widget làm khi website tải mã nhúng (theo danh sách đã lưu).">
              {(controlProps) => (
                <div className="flex gap-2">
                  <input
                    {...controlProps}
                    className={inputClass}
                    placeholder="vd. localhost"
                    value={testDomain}
                    onChange={(e) => setTestDomain(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && runTest()}
                  />
                  <Button variant="outline" onClick={runTest} disabled={testing}>
                    {testing ? "Đang kiểm tra..." : "Kiểm tra"}
                  </Button>
                </div>
              )}
            </Field>
            {testResult && (
              <div className="mt-3">
                <Notice kind={testResult.allowed ? "success" : "error"}>{testResult.detail}</Notice>
              </div>
            )}
          </div>
        </div>
      </Panel>

      <ConfirmDialog
        isOpen={confirmRotateOpen}
        title="Đổi mã công khai widget?"
        description="Tạo mã công khai mới cho đoạn mã nhúng widget của doanh nghiệp."
        impact="Mã nhúng cũ trên mọi website sẽ ngừng hoạt động ngay cho tới khi bạn dán đoạn mã mới."
        confirmLabel="Đổi mã công khai"
        busy={busy}
        busyLabel="Đang đổi mã..."
        onConfirm={performRotate}
        onCancel={() => setConfirmRotateOpen(false)}
      />
    </div>
  );
}
