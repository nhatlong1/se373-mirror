"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Moon, Sun } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { UI_TEXT } from "@/config/constants";
import { portalConfigService } from "@/services/portalConfigService";
import { AssistantConfig, WidgetThemeMode } from "@/types/portalConfig";
import { ErrorRetryState, Field, FieldGroup, LoadingRow, Notice, Panel, inputClass } from "./shared";
import { useUnsavedChangesGuard } from "./unsavedChanges";

const MAX_GREETING = 300;
const MAX_VOICE = 4000;
const AI_PHRASES = ["trí tuệ nhân tạo", "trợ lý ảo", "chatbot"];

/** Same rule as the backend (schemas/portal_config.py has_ai_notice): the word "AI" or an explicit phrase. */
export function hasAiNotice(text: string): boolean {
  const words: string[] = [];
  let current = "";
  for (const ch of text) {
    const isWordChar = ch.toLowerCase() !== ch.toUpperCase() || (ch >= "0" && ch <= "9");
    if (isWordChar) current += ch;
    else if (current) {
      words.push(current);
      current = "";
    }
  }
  if (current) words.push(current);
  if (words.includes("AI")) return true;
  const lowered = text.toLowerCase();
  return AI_PHRASES.some((p) => lowered.includes(p));
}

function splitHours(value: string | null): { enabled: boolean; opens: string; closes: string } {
  if (!value || !value.includes("-")) return { enabled: false, opens: "08:00", closes: "21:00" };
  const [opens, closes] = value.split("-", 2).map((s) => s.trim());
  return { enabled: true, opens, closes };
}

export function AssistantConfigPanel({ workspaceId }: { workspaceId: string }) {
  const [form, setForm] = useState<AssistantConfig | null>(null);
  const [savedForm, setSavedForm] = useState<AssistantConfig | null>(null);
  const [hours, setHours] = useState(splitHours(null));
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<{ kind: "success" | "error"; text: string } | null>(null);
  const reqSeqRef = useRef(0);

  const [prevWorkspaceId, setPrevWorkspaceId] = useState(workspaceId);
  if (prevWorkspaceId !== workspaceId) {
    setPrevWorkspaceId(workspaceId);
    setForm(null);
    setSavedForm(null);
    setLoadError(null);
    setNotice(null);
    setLoading(true);
  }

  const fetchAssistant = useCallback(() => {
    const reqId = ++reqSeqRef.current;
    return portalConfigService
      .getAssistant(workspaceId)
      .then((cfg) => {
        if (reqId !== reqSeqRef.current) return;
        setForm(cfg);
        setSavedForm(cfg);
        setHours(splitHours(cfg.staff_hours));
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

  const loadAssistant = useCallback(async () => {
    setLoading(true);
    setNotice(null);
    await fetchAssistant();
  }, [fetchAssistant]);

  useEffect(() => {
    void fetchAssistant();
    return () => {
      reqSeqRef.current += 1;
    };
  }, [fetchAssistant]);

  const errors = useMemo(() => {
    if (!form) return {};
    const e: Record<string, string> = {};
    if (!form.assistant_name.trim()) e.assistant_name = "Cần đặt tên trợ lý";
    if (form.greeting.trim().length < 10) e.greeting = "Lời chào quá ngắn (tối thiểu 10 ký tự)";
    else if (!hasAiNotice(form.greeting))
      e.greeting = 'Lời chào phải cho khách biết đang chat với trợ lý AI, ví dụ: "Em là trợ lý AI của tiệm".';
    if (form.brand_voice.trim().length < 20) e.brand_voice = "Giọng thương hiệu quá ngắn (tối thiểu 20 ký tự)";
    if (hours.enabled && hours.opens >= hours.closes) e.staff_hours = "Giờ mở phải trước giờ đóng";
    return e;
  }, [form, hours]);

  const invalid = Object.keys(errors).length > 0;

  const dirty = useMemo(() => {
    if (!form || !savedForm) return false;
    const currentHours = hours.enabled ? `${hours.opens}-${hours.closes}` : null;
    const savedSplit = splitHours(savedForm.staff_hours);
    const savedHours = savedSplit.enabled ? `${savedSplit.opens}-${savedSplit.closes}` : null;
    return (
      form.assistant_name !== savedForm.assistant_name ||
      form.greeting !== savedForm.greeting ||
      form.brand_voice !== savedForm.brand_voice ||
      (form.widget_theme ?? "light") !== (savedForm.widget_theme ?? "light") ||
      currentHours !== savedHours
    );
  }, [form, savedForm, hours]);

  const save = useCallback(async (): Promise<boolean> => {
    if (!form || invalid) return false;
    setSaving(true);
    setNotice(null);
    try {
      const saved = await portalConfigService.saveAssistant(workspaceId, {
        ...form,
        widget_theme: form.widget_theme ?? "light",
        staff_hours: hours.enabled ? `${hours.opens}-${hours.closes}` : null,
      });
      setForm(saved);
      setSavedForm(saved);
      setHours(splitHours(saved.staff_hours));
      setNotice({
        kind: "success",
        text: "Đã lưu. Tin trả lời kế tiếp của trợ lý dùng giọng mới ngay, không cần khởi động lại. Lời chào mới hiện ở các cuộc trò chuyện mới của widget.",
      });
      return true;
    } catch (e: unknown) {
      setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) });
      return false;
    } finally {
      setSaving(false);
    }
  }, [form, hours, invalid, workspaceId]);

  const reset = useCallback(() => {
    if (!savedForm) return;
    setForm(savedForm);
    setHours(splitHours(savedForm.staff_hours));
    setNotice(null);
  }, [savedForm]);

  useUnsavedChangesGuard("assistant", {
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
        title="Không thể tải cấu hình trợ lý"
        message={loadError}
        onRetry={loadAssistant}
        retrying={loading}
      />
    ) : null;
  }

  const update = (patch: Partial<AssistantConfig>) => setForm({ ...form, ...patch });

  return (
    <Panel
      title="Cấu hình trợ lý"
      description="Tên, lời chào, giọng thương hiệu của trợ lý AI và giờ trực của nhân viên CSKH. Thay đổi có hiệu lực ngay với tin trả lời kế tiếp."
      actions={
        <Button onClick={() => void save()} disabled={saving || invalid || !dirty}>
          {saving ? "Đang lưu..." : "Lưu cấu hình"}
        </Button>
      }
    >
      <div className="grid lg:grid-cols-[1fr_340px] gap-6">
        <div className="space-y-4">
          {notice && (
            <Notice kind={notice.kind} onClose={() => setNotice(null)}>
              {notice.text}
            </Notice>
          )}
          <Field label="Tên trợ lý" error={errors.assistant_name} hint="Agent dùng tên này khi tự giới thiệu.">
            {(controlProps) => (
              <input
                {...controlProps}
                className={inputClass}
                value={form.assistant_name}
                maxLength={60}
                onChange={(e) => update({ assistant_name: e.target.value })}
              />
            )}
          </Field>
          <Field
            label={`Lời chào đầu (${form.greeting.length}/${MAX_GREETING})`}
            error={errors.greeting}
            hint={
              <span className="text-status-success">
                ✓ Có thông báo AI. Widget tự thêm câu hướng dẫn nút &quot;{UI_TEXT.TALK_TO_HUMAN}&quot; phía sau.
              </span>
            }
          >
            {(controlProps) => (
              <textarea
                {...controlProps}
                className={`${inputClass} min-h-[72px]`}
                value={form.greeting}
                maxLength={MAX_GREETING}
                onChange={(e) => update({ greeting: e.target.value })}
              />
            )}
          </Field>
          <Field
            label={`Giọng thương hiệu (${form.brand_voice.length}/${MAX_VOICE})`}
            error={errors.brand_voice}
            hint="Xưng hô, từ cấm, độ dài câu trả lời... Đưa nguyên văn vào hướng dẫn trả lời và bước kiểm duyệt."
          >
            {(controlProps) => (
              <textarea
                {...controlProps}
                className={`${inputClass} min-h-[220px] font-mono text-xs leading-relaxed`}
                value={form.brand_voice}
                maxLength={MAX_VOICE}
                onChange={(e) => update({ brand_voice: e.target.value })}
              />
            )}
          </Field>
          <FieldGroup
            label="Giao diện khung chat (Widget)"
            hint="Áp dụng cho khung chat nhúng trên website doanh nghiệp (tải lại trang để thấy giao diện mới)."
          >
            <div className="inline-flex rounded-lg border border-edgeHair bg-surface-subtle p-1">
              {(
                [
                  { id: "light" as WidgetThemeMode, label: "Sáng (Light)", Icon: Sun },
                  { id: "dark" as WidgetThemeMode, label: "Tối (Dark)", Icon: Moon },
                ] as const
              ).map(({ id, label, Icon }) => {
                const active = (form.widget_theme ?? "light") === id;
                return (
                  <button
                    key={id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => update({ widget_theme: id })}
                    className={`inline-flex cursor-pointer items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                      active
                        ? "bg-surface text-ink shadow-xs border border-edgeHair"
                        : "text-ink-soft hover:text-ink"
                    }`}
                  >
                    <Icon className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
                    {label}
                  </button>
                );
              })}
            </div>
          </FieldGroup>
          <FieldGroup
            label="Giờ làm việc của nhân viên CSKH"
            error={errors.staff_hours}
            hint="Ngoài giờ này agent nói nhân viên sẽ liên hệ lại khi vào ca, không hứa gọi ngay."
          >
            {({ describedBy, invalid }) => (
              <div className="flex flex-wrap items-center gap-3 text-sm">
                <label className="flex items-center gap-2 text-xs">
                  <input
                    type="checkbox"
                    className="accent-[color:var(--accent)]"
                    checked={hours.enabled}
                    onChange={(e) => setHours({ ...hours, enabled: e.target.checked })}
                  />
                  Đặt giờ trực
                </label>
                <input
                  type="time"
                  className={`${inputClass} !w-32`}
                  value={hours.opens}
                  disabled={!hours.enabled}
                  onChange={(e) => setHours({ ...hours, opens: e.target.value })}
                  aria-label="Giờ bắt đầu"
                  aria-describedby={describedBy}
                  aria-invalid={invalid}
                />
                <span className="text-ink-mute">→</span>
                <input
                  type="time"
                  className={`${inputClass} !w-32`}
                  value={hours.closes}
                  disabled={!hours.enabled}
                  onChange={(e) => setHours({ ...hours, closes: e.target.value })}
                  aria-label="Giờ kết thúc"
                  aria-describedby={describedBy}
                  aria-invalid={invalid}
                />
              </div>
            )}
          </FieldGroup>
        </div>

        <aside className="space-y-2">
          <div className="text-xs font-medium text-ink-soft">
            Xem trước tin nhắn đầu trên widget ({(form.widget_theme ?? "light") === "dark" ? "Tối" : "Sáng"})
          </div>
          {(form.widget_theme ?? "light") === "dark" ? (
            <div className="rounded-xl border border-[#2C312C] bg-[#141614] p-4 space-y-3 text-[#F2F0EA]">
              <div className="text-[11px] px-2.5 py-1 rounded-md border border-[#2C312C] bg-[#1E221E] text-[#C8C3B8]">
                Bạn đang trò chuyện với trợ lý AI
              </div>
              <div className="text-[11px] font-medium text-[#9A958A]">{form.assistant_name || "Trợ lý"}</div>
              <div className="max-w-[90%] rounded-xl rounded-tl-sm border border-[#2C312C] bg-[#1E211E] px-3 py-2 text-sm leading-relaxed text-[#ECEAE3]">
                {form.greeting} Khi cần gặp nhân viên, anh/chị bấm nút &quot;{UI_TEXT.TALK_TO_HUMAN}&quot; ở đầu khung chat ạ.
              </div>
            </div>
          ) : (
            <div className="rounded-xl border border-[#E7E1D5] bg-[#FBF9F4] p-4 space-y-3 text-[#23261F]">
              <div className="text-[11px] px-2.5 py-1 rounded-md border border-[#E7E1D5] bg-white text-[#5D5A52]">
                Bạn đang trò chuyện với trợ lý AI
              </div>
              <div className="text-[11px] font-medium text-[#6F695F]">{form.assistant_name || "Trợ lý"}</div>
              <div className="max-w-[90%] rounded-xl rounded-tl-sm border border-[#E7E1D5] bg-white px-3 py-2 text-sm leading-relaxed text-[#2B2E28]">
                {form.greeting} Khi cần gặp nhân viên, anh/chị bấm nút &quot;{UI_TEXT.TALK_TO_HUMAN}&quot; ở đầu khung chat ạ.
              </div>
            </div>
          )}
        </aside>
      </div>
    </Panel>
  );
}
