"use client";

import React, { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
import { portalConfigService } from "@/services/portalConfigService";
import { WidgetConfigView } from "@/types/portalConfig";
import { Field, LoadingRow, Notice, Panel, copyText, inputClass } from "./shared";

const DOMAIN_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789.-";
const MAX_DOMAINS = 20;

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
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ kind: "success" | "error" | "info"; text: string } | null>(null);
  const [origin, setOrigin] = useState("");
  const [testDomain, setTestDomain] = useState("");
  const [testResult, setTestResult] = useState<{ allowed: boolean; detail: string } | null>(null);

  useEffect(() => setOrigin(window.location.origin), []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setNotice(null);
    setTestResult(null);
    portalConfigService
      .getWidget(workspaceId)
      .then((w) => {
        if (cancelled) return;
        setCfg(w);
        setDomains(w.allowed_domains);
      })
      .catch((e: unknown) => !cancelled && setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) }))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  const snippet = useMemo(
    () =>
      cfg
        ? `<script src="${origin}/embed.js" data-workspace-id="${cfg.workspace_id}" data-public-key="${cfg.public_key}" async></script>`
        : "",
    [cfg, origin]
  );
  const dirty = cfg !== null && JSON.stringify(domains) !== JSON.stringify(cfg.allowed_domains);

  if (loading) return <LoadingRow />;
  if (!cfg) return notice ? <Notice kind="error">{notice.text}</Notice> : null;

  const addDomain = () => {
    const { domain, error } = normalizeDomain(newDomain);
    if (error || !domain) return setDomainError(error ?? "Tên miền không hợp lệ");
    if (domains.includes(domain)) return setDomainError("Tên miền đã có trong danh sách");
    if (domains.length >= MAX_DOMAINS) return setDomainError(`Tối đa ${MAX_DOMAINS} tên miền`);
    setDomains([...domains, domain]);
    setNewDomain("");
    setDomainError(null);
  };

  const saveDomains = async () => {
    setBusy(true);
    setNotice(null);
    try {
      const saved = await portalConfigService.saveWidget(workspaceId, domains);
      setCfg(saved);
      setDomains(saved.allowed_domains);
      setTestResult(null);
      setNotice({ kind: "success", text: "Đã lưu danh sách tên miền. Có hiệu lực ngay ở lần tải widget kế tiếp." });
    } catch (e: unknown) {
      setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
    }
  };

  const rotate = async () => {
    if (!window.confirm("Đổi public key? Mã nhúng cũ trên mọi website sẽ ngừng hoạt động cho tới khi dán mã mới.")) return;
    setBusy(true);
    setNotice(null);
    try {
      const saved = await portalConfigService.rotateKey(workspaceId);
      setCfg(saved);
      setNotice({ kind: "info", text: "Đã đổi public key. Hãy copy mã nhúng mới và dán lại vào website." });
    } catch (e: unknown) {
      setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
    }
  };

  const runTest = async () => {
    const { domain, error } = normalizeDomain(testDomain);
    if (error || !domain) return setTestResult({ allowed: false, detail: error ?? "Tên miền không hợp lệ" });
    setTestResult(await portalConfigService.checkWidgetDomain(workspaceId, cfg.public_key, domain));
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
        code="S8"
        title="Mã nhúng widget"
        description="Dán đoạn <script> này vào website (trong <head> hoặc trước </body>). Mã chỉ chứa workspace_id và public key công khai, không có secret (de_tai_03 §1.5)."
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
              📋 Copy mã nhúng
            </Button>
            <Button variant="ghost" size="sm" onClick={rotate} disabled={busy}>
              🔄 Đổi public key
            </Button>
          </>
        }
      >
        <pre className="text-xs font-mono bg-zinc-950 text-emerald-300 rounded-xl p-4 overflow-x-auto whitespace-pre-wrap break-all">
          {snippet}
        </pre>
        <div className="mt-3 flex flex-wrap gap-4 text-xs text-zinc-500">
          <span>
            Public key: <code className="font-mono text-zinc-700 dark:text-zinc-300">{cfg.public_key}</code>
          </span>
          <a href={previewUrl} target="_blank" rel="noreferrer" className="text-blue-600 hover:underline">
            Xem thử widget (tên miền localhost) ↗
          </a>
        </div>
      </Panel>

      <Panel
        code="S8"
        title="Tên miền được phép nhúng (allowlist)"
        description="Widget chỉ hiện trên các tên miền dưới đây; subdomain (vd. www.) được cho phép tự động. Danh sách trống = widget bị chặn ở mọi website."
        actions={
          <Button onClick={saveDomains} disabled={busy || !dirty}>
            {busy ? "Đang lưu..." : "💾 Lưu danh sách"}
          </Button>
        }
      >
        <div className="grid lg:grid-cols-2 gap-6">
          <div>
            <div className="flex gap-2">
              <input
                className={inputClass}
                placeholder="vd. tiemhoa-cuatoi.vn hoặc https://shop.vn/trang-chu"
                value={newDomain}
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
            {domainError && <div className="text-[11px] text-red-600 dark:text-red-400 mt-1">{domainError}</div>}
            <ul className="mt-3 divide-y divide-zinc-200 dark:divide-zinc-800 border border-zinc-200 dark:border-zinc-800 rounded-xl">
              {domains.length === 0 && <li className="px-3 py-3 text-xs text-zinc-500">Chưa có tên miền nào.</li>}
              {domains.map((d) => (
                <li key={d} className="px-3 py-2 flex items-center justify-between text-sm">
                  <span className="font-mono">{d}</span>
                  <button
                    onClick={() => setDomains(domains.filter((x) => x !== d))}
                    className="text-xs text-red-600 hover:underline"
                    aria-label={`Bỏ ${d}`}
                  >
                    ✕ Bỏ
                  </button>
                </li>
              ))}
            </ul>
            {dirty && <div className="text-[11px] text-amber-600 mt-2">Có thay đổi chưa lưu.</div>}
          </div>
          <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 p-4 bg-zinc-50 dark:bg-zinc-950">
            <Field label="Kiểm tra một tên miền" hint="Chạy đúng phép kiểm tra widget làm khi website tải mã nhúng (theo danh sách đã lưu).">
              <div className="flex gap-2">
                <input
                  className={inputClass}
                  placeholder="vd. localhost"
                  value={testDomain}
                  onChange={(e) => setTestDomain(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && runTest()}
                />
                <Button variant="outline" onClick={runTest}>
                  Kiểm tra
                </Button>
              </div>
            </Field>
            {testResult && (
              <div className="mt-3">
                <Notice kind={testResult.allowed ? "success" : "error"}>{testResult.detail}</Notice>
              </div>
            )}
          </div>
        </div>
      </Panel>
    </div>
  );
}
