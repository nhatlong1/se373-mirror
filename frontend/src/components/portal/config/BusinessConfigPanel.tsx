"use client";

import React, { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
import { portalConfigService } from "@/services/portalConfigService";
import { ApprovalThreshold, BusinessConfigView, RequestType } from "@/types/portalConfig";
import { Field, LoadingRow, Notice, Panel, inputClass } from "./shared";

const REQUEST_TYPES: { type: RequestType; label: string }[] = [
  { type: "refund", label: "Hoàn tiền" },
  { type: "exchange", label: "Đổi trả" },
  { type: "discount", label: "Giảm giá / voucher" },
];
const PHONE_CHARS = "0123456789 +.-()";

function phoneError(value: string | null): string | undefined {
  if (!value || !value.trim()) return undefined;
  if ([...value.trim()].some((ch) => !PHONE_CHARS.includes(ch))) return "Chỉ gồm chữ số, khoảng trắng và + . - ( )";
  if ([...value].filter((ch) => ch >= "0" && ch <= "9").length < 8) return "Cần ít nhất 8 chữ số";
  return undefined;
}

function withAllTypes(list: ApprovalThreshold[]): ApprovalThreshold[] {
  return REQUEST_TYPES.map(
    ({ type }) => list.find((t) => t.request_type === type) ?? { request_type: type, auto_approve_max_vnd: null }
  );
}

export function BusinessConfigPanel({ workspaceId }: { workspaceId: string }) {
  const [form, setForm] = useState<BusinessConfigView | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<{ kind: "success" | "error"; text: string } | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setNotice(null);
    portalConfigService
      .getBusiness(workspaceId)
      .then((cfg) => !cancelled && setForm({ ...cfg, approval_thresholds: withAllTypes(cfg.approval_thresholds) }))
      .catch((e: unknown) => !cancelled && setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) }))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  const errors = useMemo(() => {
    if (!form) return {};
    const e: Record<string, string | undefined> = {
      brand_name: form.brand_name.trim() ? undefined : "Cần tên doanh nghiệp",
      hotline: phoneError(form.hotline),
      zalo: phoneError(form.zalo),
      kb: form.kb_relevance_threshold >= 0 && form.kb_relevance_threshold <= 1 ? undefined : "Trong khoảng 0 – 1",
      retention:
        form.profile_retention_days >= 1 && form.profile_retention_days <= 90 ? undefined : "Từ 1 đến 90 ngày (de_tai_03 UC-06)",
    };
    return Object.fromEntries(Object.entries(e).filter(([, v]) => v)) as Record<string, string>;
  }, [form]);

  if (loading) return <LoadingRow />;
  if (!form) return notice ? <Notice kind="error">{notice.text}</Notice> : null;

  const update = (patch: Partial<BusinessConfigView>) => setForm({ ...form, ...patch });
  const setThreshold = (type: RequestType, value: number | null) =>
    update({
      approval_thresholds: form.approval_thresholds.map((t) =>
        t.request_type === type ? { ...t, auto_approve_max_vnd: value } : t
      ),
    });

  const save = async () => {
    setSaving(true);
    setNotice(null);
    try {
      const saved = await portalConfigService.saveBusiness(workspaceId, {
        brand_name: form.brand_name,
        hotline: form.hotline?.trim() || null,
        zalo: form.zalo?.trim() || null,
        kb_relevance_threshold: form.kb_relevance_threshold,
        profile_retention_days: form.profile_retention_days,
        approval_thresholds: form.approval_thresholds,
      });
      setForm({ ...saved, approval_thresholds: withAllTypes(saved.approval_thresholds) });
      setNotice({ kind: "success", text: "Đã lưu. Agent dùng ngưỡng mới từ câu hỏi kế tiếp; widget hiện tên và hotline mới ở lần tải sau." });
    } catch (e: unknown) {
      setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) });
    } finally {
      setSaving(false);
    }
  };

  const api = form.api_profile || {};
  return (
    <Panel
      code="S7"
      title="Cấu hình doanh nghiệp & ngưỡng"
      description="Thông tin hiển thị cho khách và các ngưỡng chủ doanh nghiệp tự đặt: ngưỡng điểm liên quan của kho tri thức (BizCare §3.4.a), hạn lưu hồ sơ khách (§3.7.a), ngưỡng duyệt yêu cầu tiền (policy.yaml)."
      actions={
        <Button onClick={save} disabled={saving || Object.keys(errors).length > 0}>
          {saving ? "Đang lưu..." : "💾 Lưu cấu hình"}
        </Button>
      }
    >
      <div className="grid lg:grid-cols-[1fr_320px] gap-6">
        <div className="space-y-5">
          {notice && (
            <Notice kind={notice.kind} onClose={() => setNotice(null)}>
              {notice.text}
            </Notice>
          )}
          <div className="grid sm:grid-cols-3 gap-4">
            <Field label="Tên hiển thị" error={errors.brand_name}>
              <input className={inputClass} value={form.brand_name} maxLength={100} onChange={(e) => update({ brand_name: e.target.value })} />
            </Field>
            <Field label="Hotline" error={errors.hotline}>
              <input className={inputClass} value={form.hotline ?? ""} maxLength={30} onChange={(e) => update({ hotline: e.target.value })} />
            </Field>
            <Field label="Zalo" error={errors.zalo}>
              <input className={inputClass} value={form.zalo ?? ""} maxLength={30} onChange={(e) => update({ zalo: e.target.value })} />
            </Field>
          </div>

          <div className="grid sm:grid-cols-2 gap-4">
            <Field
              label={`Ngưỡng điểm liên quan: ${form.kb_relevance_threshold.toFixed(2)}`}
              error={errors.kb}
              hint="Đoạn tri thức có điểm cosine dưới ngưỡng không được dùng để trả lời; cao hơn = chặt hơn, dễ trả lời “chưa có thông tin”."
            >
              <div className="flex items-center gap-3">
                <input
                  type="range"
                  min={0}
                  max={1}
                  step={0.01}
                  value={form.kb_relevance_threshold}
                  onChange={(e) => update({ kb_relevance_threshold: Number(e.target.value) })}
                  className="flex-1 accent-blue-600"
                  aria-label="Ngưỡng điểm liên quan"
                />
                <input
                  type="number"
                  min={0}
                  max={1}
                  step={0.01}
                  className={`${inputClass} !w-24`}
                  value={form.kb_relevance_threshold}
                  onChange={(e) => update({ kb_relevance_threshold: Number(e.target.value) })}
                />
              </div>
            </Field>
            <Field label="Hạn lưu hồ sơ khách (ngày không tương tác)" error={errors.retention} hint="Tối đa 90 ngày; quá hạn hồ sơ tự xoá.">
              <input
                type="number"
                min={1}
                max={90}
                className={inputClass}
                value={form.profile_retention_days}
                onChange={(e) => update({ profile_retention_days: Number(e.target.value) })}
              />
            </Field>
          </div>

          <div>
            <div className="text-xs font-semibold text-zinc-700 dark:text-zinc-300 mb-1">Ngưỡng duyệt yêu cầu liên quan tới tiền</div>
            <p className="text-[11px] text-zinc-500 mb-2">
              Yêu cầu có giá trị vượt ngưỡng luôn phải chờ nhân viên duyệt; để trống = mọi yêu cầu đều chờ duyệt. Trợ lý không bao giờ tự hứa tiền/ưu đãi; reviewer UC-08 đối chiếu với policy.yaml này.
            </p>
            <div className="overflow-hidden rounded-xl border border-zinc-200 dark:border-zinc-800">
              <table className="w-full text-sm">
                <thead className="bg-zinc-50 dark:bg-zinc-950 text-xs text-zinc-500">
                  <tr>
                    <th className="text-left px-3 py-2 font-semibold">Loại yêu cầu</th>
                    <th className="text-left px-3 py-2 font-semibold">Ngưỡng (VND)</th>
                  </tr>
                </thead>
                <tbody>
                  {REQUEST_TYPES.map(({ type, label }) => {
                    const value = form.approval_thresholds.find((t) => t.request_type === type)?.auto_approve_max_vnd ?? null;
                    return (
                      <tr key={type} className="border-t border-zinc-200 dark:border-zinc-800">
                        <td className="px-3 py-2">
                          {label} <span className="text-[10px] font-mono text-zinc-400">{type}</span>
                        </td>
                        <td className="px-3 py-2">
                          <input
                            type="number"
                            min={0}
                            step={10000}
                            placeholder="Luôn cần nhân viên duyệt"
                            className={`${inputClass} !w-56`}
                            value={value ?? ""}
                            onChange={(e) => setThreshold(type, e.target.value === "" ? null : Math.max(0, Number(e.target.value)))}
                          />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        </div>

        <aside className="rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950 p-4 text-xs space-y-2 h-fit">
          <div className="font-semibold text-zinc-700 dark:text-zinc-300">Thông tin từ API nghiệp vụ (chỉ đọc)</div>
          <p className="text-zinc-500">Agent lấy chi nhánh, ngành, múi giờ từ mô tả <code>/meta</code> của API doanh nghiệp.</p>
          <dl className="space-y-1">
            <div><dt className="inline text-zinc-500">Tên: </dt><dd className="inline">{api.name || "—"}</dd></div>
            <div><dt className="inline text-zinc-500">Ngành: </dt><dd className="inline">{api.industry || "—"}</dd></div>
            <div><dt className="inline text-zinc-500">Múi giờ: </dt><dd className="inline">{api.timezone || "—"}</dd></div>
          </dl>
          {api.locations && api.locations.length > 0 && (
            <ul className="list-disc pl-4 space-y-1 text-zinc-600 dark:text-zinc-400">
              {api.locations.map((loc) => (
                <li key={loc.id}>
                  <span className="font-semibold">{loc.name}</span>: {loc.address}
                </li>
              ))}
            </ul>
          )}
        </aside>
      </div>
    </Panel>
  );
}
