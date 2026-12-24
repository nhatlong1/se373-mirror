"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { authService } from "@/services/authService";
import { portalConfigService } from "@/services/portalConfigService";
import { BusinessApiView, BusinessConfigView, ReviewTrigger } from "@/types/portalConfig";
import { BusinessApiCard } from "./BusinessApiCard";
import { ErrorRetryState, Field, FieldGroup, LoadingRow, Notice, Panel, inputClass } from "./shared";
import { useUnsavedChangesGuard } from "./unsavedChanges";

/** Same order as ReviewTrigger in the backend; all on for a new workspace. */
const REVIEW_TRIGGERS: { value: ReviewTrigger; label: string; hint: string }[] = [
  { value: "complaint", label: "Khiếu nại", hint: "Khách phàn nàn về đơn hàng, dịch vụ" },
  { value: "refund_return", label: "Hoàn tiền / đổi trả", hint: "Khách đòi hoàn tiền hoặc đổi trả hàng" },
  { value: "human_request", label: "Yêu cầu gặp nhân viên", hint: "Khách muốn nói chuyện với người thật" },
  { value: "angry", label: "Khách bức xúc", hint: "Tin nhắn của khách rất gay gắt" },
  { value: "ungrounded_facts", label: "Dữ liệu chưa khớp hệ thống", hint: "Câu trả lời có số liệu không khớp kết quả tra cứu" },
];
const PHONE_CHARS = "0123456789 +.-()";

function phoneError(value: string | null): string | undefined {
  if (!value || !value.trim()) return undefined;
  if ([...value.trim()].some((ch) => !PHONE_CHARS.includes(ch))) return "Chỉ gồm chữ số, khoảng trắng và + . - ( )";
  if ([...value].filter((ch) => ch >= "0" && ch <= "9").length < 8) return "Cần ít nhất 8 chữ số";
  return undefined;
}

export function BusinessConfigPanel({ workspaceId }: { workspaceId: string }) {
  const [form, setForm] = useState<BusinessConfigView | null>(null);
  const [savedForm, setSavedForm] = useState<BusinessConfigView | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<{ kind: "success" | "error"; text: string } | null>(null);
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false);
  const [deleteConfirmText, setDeleteConfirmText] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [apiView, setApiView] = useState<BusinessApiView | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [apiLoading, setApiLoading] = useState(false);
  const businessReqRef = useRef(0);
  const apiReqRef = useRef(0);

  /** Re-read the read-only `/meta` profile; used after a successful check so the card updates in place. */
  const reloadBusiness = useCallback(async () => {
    const cfg = await portalConfigService.getBusiness(workspaceId);
    setForm(cfg);
    setSavedForm(cfg);
  }, [workspaceId]);

  const loadBusiness = useCallback(async () => {
    const reqId = ++businessReqRef.current;
    setLoading(true);
    setNotice(null);
    try {
      const cfg = await portalConfigService.getBusiness(workspaceId);
      if (reqId !== businessReqRef.current) return;
      setForm(cfg);
      setSavedForm(cfg);
      setLoadError(null);
    } catch (e: unknown) {
      if (reqId !== businessReqRef.current) return;
      setLoadError(e instanceof Error ? e.message : String(e));
    } finally {
      if (reqId === businessReqRef.current) {
        setLoading(false);
      }
    }
  }, [workspaceId]);

  // The Business API block is independent: a failure or retry here must not block or clear the main form.
  const loadBusinessApi = useCallback(async () => {
    const reqId = ++apiReqRef.current;
    setApiLoading(true);
    try {
      const v = await portalConfigService.getBusinessApi(workspaceId);
      if (reqId !== apiReqRef.current) return;
      setApiView(v);
      setApiError(null);
    } catch (e: unknown) {
      if (reqId !== apiReqRef.current) return;
      setApiView(null);
      setApiError(e instanceof Error ? e.message : String(e));
    } finally {
      if (reqId === apiReqRef.current) {
        setApiLoading(false);
      }
    }
  }, [workspaceId]);

  useEffect(() => {
    setForm(null);
    setSavedForm(null);
    setLoadError(null);
    setApiView(null);
    setApiError(null);
    loadBusiness();
    loadBusinessApi();
    return () => {
      businessReqRef.current += 1;
      apiReqRef.current += 1;
    };
  }, [loadBusiness, loadBusinessApi]);

  const errors = useMemo(() => {
    if (!form) return {};
    const e: Record<string, string | undefined> = {
      brand_name: form.brand_name.trim() ? undefined : "Cần tên doanh nghiệp",
      hotline: phoneError(form.hotline),
      zalo: phoneError(form.zalo),
      kb: form.kb_relevance_threshold >= 0 && form.kb_relevance_threshold <= 1 ? undefined : "Trong khoảng 0 – 1",
      retention:
        form.profile_retention_days >= 1 && form.profile_retention_days <= 90 ? undefined : "Từ 1 đến 90 ngày",
    };
    return Object.fromEntries(Object.entries(e).filter(([, v]) => v)) as Record<string, string>;
  }, [form]);

  const invalid = Object.keys(errors).length > 0;

  const dirty = useMemo(() => {
    if (!form || !savedForm) return false;
    return (
      form.brand_name !== savedForm.brand_name ||
      (form.hotline ?? "") !== (savedForm.hotline ?? "") ||
      (form.zalo ?? "") !== (savedForm.zalo ?? "") ||
      form.kb_relevance_threshold !== savedForm.kb_relevance_threshold ||
      form.profile_retention_days !== savedForm.profile_retention_days ||
      JSON.stringify(form.review_triggers) !== JSON.stringify(savedForm.review_triggers)
    );
  }, [form, savedForm]);

  const save = useCallback(async (): Promise<boolean> => {
    if (!form || invalid) return false;
    setSaving(true);
    setNotice(null);
    try {
      const saved = await portalConfigService.saveBusiness(workspaceId, {
        brand_name: form.brand_name,
        hotline: form.hotline?.trim() || null,
        zalo: form.zalo?.trim() || null,
        kb_relevance_threshold: form.kb_relevance_threshold,
        profile_retention_days: form.profile_retention_days,
        review_triggers: form.review_triggers,
      });
      setForm(saved);
      setSavedForm(saved);
      setNotice({
        kind: "success",
        text: "Đã lưu. Agent dùng ngưỡng và điều kiện duyệt mới từ câu hỏi kế tiếp; widget hiện tên, hotline, Zalo mới ở lần tải sau.",
      });
      return true;
    } catch (e: unknown) {
      setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) });
      return false;
    } finally {
      setSaving(false);
    }
  }, [form, invalid, workspaceId]);

  const reset = useCallback(() => {
    if (!savedForm) return;
    setForm(savedForm);
    setNotice(null);
  }, [savedForm]);

  useUnsavedChangesGuard("business-config", {
    dirty,
    isValid: !invalid,
    saving,
    save,
    reset,
  });

  if (loading && !form && !loadError) return <LoadingRow />;
  if (!form) {
    return loadError ? (
      <ErrorRetryState
        title="Không thể tải cấu hình doanh nghiệp"
        message={loadError}
        onRetry={loadBusiness}
        retrying={loading}
      />
    ) : null;
  }

  const update = (patch: Partial<BusinessConfigView>) => setForm({ ...form, ...patch });
  const toggleTrigger = (value: ReviewTrigger, on: boolean) => {
    const chosen = new Set(form.review_triggers);
    if (on) chosen.add(value);
    else chosen.delete(value);
    update({ review_triggers: REVIEW_TRIGGERS.map((t) => t.value).filter((v) => chosen.has(v)) });
  };

  const handleDeleteWorkspace = async () => {
    if (deleteConfirmText.trim().toLowerCase() !== workspaceId.toLowerCase()) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      await authService.deleteWorkspace(workspaceId);
      if (typeof window !== "undefined") {
        window.location.href = "/portal";
      }
    } catch (e: unknown) {
      setDeleteError(e instanceof Error ? e.message : String(e));
      setDeleting(false);
    }
  };

  return (
    <div className="space-y-6">
      <BusinessApiCard
        key={workspaceId}
        workspaceId={workspaceId}
        view={apiView}
        loadError={apiError}
        retryingLoad={apiLoading}
        onRetryLoad={loadBusinessApi}
        onViewChange={(v) => {
          setApiView(v);
          setApiError(null);
        }}
        onSynced={reloadBusiness}
      />
      <Panel
        title="Cấu hình doanh nghiệp & ngưỡng"
        description="Thông tin hiển thị cho khách (hotline, Zalo dùng trong mọi câu mời liên hệ nhân viên), độ liên quan của kho tri thức, hạn lưu hồ sơ khách và các trường hợp cần nhân viên duyệt câu trả lời."
        actions={
          <Button onClick={() => void save()} disabled={saving || invalid || !dirty}>
            {saving ? "Đang lưu..." : "Lưu cấu hình"}
          </Button>
        }
      >
        <div className="space-y-5">
          {notice && (
            <Notice kind={notice.kind} onClose={() => setNotice(null)}>
              {notice.text}
            </Notice>
          )}
          <div className="grid sm:grid-cols-3 gap-4">
            <Field label="Tên hiển thị" error={errors.brand_name}>
              {(controlProps) => (
                <input
                  {...controlProps}
                  className={inputClass}
                  value={form.brand_name}
                  maxLength={100}
                  onChange={(e) => update({ brand_name: e.target.value })}
                />
              )}
            </Field>
            <Field label="Hotline" error={errors.hotline}>
              {(controlProps) => (
                <input
                  {...controlProps}
                  className={inputClass}
                  value={form.hotline ?? ""}
                  maxLength={30}
                  onChange={(e) => update({ hotline: e.target.value })}
                />
              )}
            </Field>
            <Field label="Zalo" error={errors.zalo}>
              {(controlProps) => (
                <input
                  {...controlProps}
                  className={inputClass}
                  value={form.zalo ?? ""}
                  maxLength={30}
                  onChange={(e) => update({ zalo: e.target.value })}
                />
              )}
            </Field>
          </div>

          <div className="grid sm:grid-cols-2 gap-4">
            <FieldGroup
              label={`Ngưỡng điểm liên quan: ${form.kb_relevance_threshold.toFixed(2)}`}
              error={errors.kb}
              hint="Đoạn tri thức có điểm cosine dưới ngưỡng không được dùng để trả lời; cao hơn = chặt hơn, dễ trả lời “chưa có thông tin”."
            >
              {({ describedBy, invalid }) => (
                <div className="flex items-center gap-3">
                  <input
                    type="range"
                    min={0}
                    max={1}
                    step={0.01}
                    value={form.kb_relevance_threshold}
                    onChange={(e) => update({ kb_relevance_threshold: Number(e.target.value) })}
                    className="flex-1 accent-[color:var(--accent)]"
                    aria-label="Ngưỡng điểm liên quan"
                    aria-describedby={describedBy}
                    aria-invalid={invalid}
                  />
                  <input
                    type="number"
                    min={0}
                    max={1}
                    step={0.01}
                    className={`${inputClass} !w-24`}
                    value={form.kb_relevance_threshold}
                    onChange={(e) => update({ kb_relevance_threshold: Number(e.target.value) })}
                    aria-label="Ngưỡng điểm liên quan (nhập số)"
                    aria-describedby={describedBy}
                    aria-invalid={invalid}
                  />
                </div>
              )}
            </FieldGroup>
            <Field label="Hạn lưu hồ sơ khách (ngày không tương tác)" error={errors.retention} hint="Tối đa 90 ngày; quá hạn hồ sơ tự xoá.">
              {(controlProps) => (
                <input
                  {...controlProps}
                  type="number"
                  min={1}
                  max={90}
                  className={inputClass}
                  value={form.profile_retention_days}
                  onChange={(e) => update({ profile_retention_days: Number(e.target.value) })}
                />
              )}
            </Field>
          </div>

          <fieldset>
            <legend className="text-xs font-semibold text-ink mb-1">Duyệt phản hồi trước khi gửi khách</legend>
            <p className="text-[11px] text-ink-mute mb-2">
              Câu trả lời rơi vào trường hợp đang bật sẽ chờ nhân viên duyệt rồi mới tới khách (trong lúc đó khách nhận câu báo cần nhân viên xem lại). Tắt hết = trợ lý trả lời ngay.
            </p>
            <div className="grid sm:grid-cols-2 gap-2">
              {REVIEW_TRIGGERS.map(({ value, label, hint }) => (
                <label
                  key={value}
                  className="flex items-start gap-2 rounded-lg border border-edgeHair px-3 py-2 cursor-pointer hover:border-edgeStrong"
                >
                  <input
                    type="checkbox"
                    className="mt-0.5 accent-[color:var(--accent)]"
                    checked={form.review_triggers.includes(value)}
                    onChange={(e) => toggleTrigger(value, e.target.checked)}
                  />
                  <span>
                    <span className="block text-sm text-ink">{label}</span>
                    <span className="block text-[11px] text-ink-mute">{hint}</span>
                  </span>
                </label>
              ))}
            </div>
          </fieldset>
        </div>
      </Panel>

      <div className="rounded-2xl border border-red-500/30 bg-red-500/5 p-5">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <h3 className="text-sm font-semibold text-red-400">Vùng nguy hiểm — Xóa doanh nghiệp</h3>
            <p className="mt-1 text-xs text-ink-mute">
              Xóa vĩnh viễn doanh nghiệp <code className="font-mono text-ink">{workspaceId}</code> khỏi tài khoản chủ sở hữu, gỡ cấu hình và dữ liệu cục bộ. Hành động này không thể hoàn tác.
            </p>
          </div>
          <button
            type="button"
            aria-expanded={showDeleteConfirm}
            onClick={() => {
              setShowDeleteConfirm((prev) => !prev);
              setDeleteConfirmText("");
              setDeleteError(null);
            }}
            className="shrink-0 cursor-pointer rounded-lg border border-red-500/40 bg-red-500/10 px-3.5 py-2 text-xs font-semibold text-red-400 transition-colors hover:bg-red-500/20 bizcare-focus"
          >
            Xóa doanh nghiệp
          </button>
        </div>

        {showDeleteConfirm && (
          <div className="mt-4 space-y-3 border-t border-red-500/20 pt-4">
            {deleteError && <Notice kind="error" onClose={() => setDeleteError(null)}>{deleteError}</Notice>}
            <p className="text-xs text-ink-soft">
              Nhập chính xác mã doanh nghiệp <strong className="font-mono text-ink">{workspaceId}</strong> để xác nhận xóa:
            </p>
            <div className="flex flex-col sm:flex-row gap-2">
              <input
                type="text"
                value={deleteConfirmText}
                onChange={(e) => setDeleteConfirmText(e.target.value)}
                placeholder={workspaceId}
                aria-label="Xác nhận mã doanh nghiệp cần xóa"
                className={`${inputClass} sm:max-w-xs font-mono`}
                disabled={deleting}
              />
              <button
                type="button"
                disabled={deleting || deleteConfirmText.trim().toLowerCase() !== workspaceId.toLowerCase()}
                onClick={handleDeleteWorkspace}
                className="rounded-lg bg-red-600 px-3.5 py-2 text-xs font-semibold text-white transition-colors hover:bg-red-700 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {deleting ? "Đang xóa..." : "Xác nhận xóa vĩnh viễn"}
              </button>
              <button
                type="button"
                disabled={deleting}
                onClick={() => {
                  setShowDeleteConfirm(false);
                  setDeleteConfirmText("");
                  setDeleteError(null);
                }}
                className="rounded-lg border border-edgeHair px-3.5 py-2 text-xs font-medium text-ink-soft hover:border-edgeStrong"
              >
                Hủy
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
