"use client";

import React, { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
import { UI_TEXT } from "@/config/constants";
import { portalConfigService } from "@/services/portalConfigService";
import { AssistantConfig } from "@/types/portalConfig";
import { Field, LoadingRow, Notice, Panel, inputClass } from "./shared";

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
  const [hours, setHours] = useState(splitHours(null));
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<{ kind: "success" | "error"; text: string } | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setNotice(null);
    portalConfigService
      .getAssistant(workspaceId)
      .then((cfg) => {
        if (cancelled) return;
        setForm(cfg);
        setHours(splitHours(cfg.staff_hours));
      })
      .catch((e: unknown) => !cancelled && setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) }))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  const errors = useMemo(() => {
    if (!form) return {};
    const e: Record<string, string> = {};
    if (!form.assistant_name.trim()) e.assistant_name = "Cần đặt tên trợ lý";
    if (form.greeting.trim().length < 10) e.greeting = "Lời chào quá ngắn (tối thiểu 10 ký tự)";
    else if (!hasAiNotice(form.greeting))
      e.greeting = 'Lời chào phải cho khách biết đang chat với trợ lý AI, vd. "Em là trợ lý AI của tiệm" (de_tai_03 §1.5)';
    if (form.brand_voice.trim().length < 20) e.brand_voice = "Giọng thương hiệu quá ngắn (tối thiểu 20 ký tự)";
    if (hours.enabled && hours.opens >= hours.closes) e.staff_hours = "Giờ mở phải trước giờ đóng";
    return e;
  }, [form, hours]);

  if (loading) return <LoadingRow />;
  if (!form) return notice ? <Notice kind="error">{notice.text}</Notice> : null;

  const update = (patch: Partial<AssistantConfig>) => setForm({ ...form, ...patch });
  const invalid = Object.keys(errors).length > 0;

  const save = async () => {
    setSaving(true);
    setNotice(null);
    try {
      const saved = await portalConfigService.saveAssistant(workspaceId, {
        ...form,
        staff_hours: hours.enabled ? `${hours.opens}-${hours.closes}` : null,
      });
      setForm(saved);
      setHours(splitHours(saved.staff_hours));
      setNotice({
        kind: "success",
        text: "Đã lưu. Tin trả lời kế tiếp của trợ lý dùng giọng mới ngay, không cần khởi động lại. Lời chào mới hiện ở các cuộc trò chuyện mới của widget.",
      });
    } catch (e: unknown) {
      setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) });
    } finally {
      setSaving(false);
    }
  };

  return (
    <Panel
      code="S6"
      title="Cấu hình trợ lý"
      description="Tên, lời chào và giọng thương hiệu của trợ lý AI. Agent đọc lại cấu hình ở mỗi tin nhắn (brand_voice.md, widget.json, agent.yaml của workspace) nên thay đổi có hiệu lực ngay với tin trả lời kế tiếp."
      actions={
        <Button onClick={save} disabled={saving || invalid}>
          {saving ? "Đang lưu..." : "💾 Lưu cấu hình"}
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
            <input
              className={inputClass}
              value={form.assistant_name}
              maxLength={60}
              onChange={(e) => update({ assistant_name: e.target.value })}
            />
          </Field>
          <Field
            label={`Lời chào đầu (${form.greeting.length}/${MAX_GREETING})`}
            error={errors.greeting}
            hint={
              <span className="text-emerald-700 dark:text-emerald-400">
                ✓ Có thông báo AI. Widget tự thêm câu hướng dẫn nút &quot;{UI_TEXT.TALK_TO_HUMAN}&quot; phía sau.
              </span>
            }
          >
            <textarea
              className={`${inputClass} min-h-[72px]`}
              value={form.greeting}
              maxLength={MAX_GREETING}
              onChange={(e) => update({ greeting: e.target.value })}
            />
          </Field>
          <Field
            label={`Giọng thương hiệu — brand_voice.md (${form.brand_voice.length}/${MAX_VOICE})`}
            error={errors.brand_voice}
            hint="Xưng hô, từ cấm, độ dài câu trả lời... Đưa nguyên văn vào prompt UC-02/UC-03 và luật của reviewer UC-08."
          >
            <textarea
              className={`${inputClass} min-h-[220px] font-mono text-xs leading-relaxed`}
              value={form.brand_voice}
              maxLength={MAX_VOICE}
              onChange={(e) => update({ brand_voice: e.target.value })}
            />
          </Field>
          <Field
            label="Giờ làm việc của nhân viên CSKH"
            error={errors.staff_hours}
            hint="Ngoài giờ này agent nói nhân viên sẽ liên hệ lại khi vào ca, không hứa gọi ngay."
          >
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <label className="flex items-center gap-2 text-xs">
                <input
                  type="checkbox"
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
              />
              <span className="text-zinc-400">→</span>
              <input
                type="time"
                className={`${inputClass} !w-32`}
                value={hours.closes}
                disabled={!hours.enabled}
                onChange={(e) => setHours({ ...hours, closes: e.target.value })}
                aria-label="Giờ kết thúc"
              />
            </div>
          </Field>
        </div>

        <aside className="space-y-2">
          <div className="text-xs font-semibold text-zinc-600 dark:text-zinc-400">Xem trước tin nhắn đầu trên widget</div>
          <div className="rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950 p-4 space-y-3">
            <div className="text-[11px] px-2 py-1 rounded-lg bg-blue-50 dark:bg-blue-950/50 text-blue-700 dark:text-blue-300">
              🤖 Bạn đang trò chuyện với trợ lý AI
            </div>
            <div className="text-[11px] font-semibold text-zinc-500">{form.assistant_name || "Trợ lý"}</div>
            <div className="max-w-[90%] rounded-2xl rounded-tl-sm bg-white dark:bg-zinc-800 border border-zinc-200 dark:border-zinc-700 px-3 py-2 text-sm leading-relaxed">
              {form.greeting} Khi cần gặp nhân viên, anh/chị bấm nút &quot;{UI_TEXT.TALK_TO_HUMAN}&quot; ở đầu khung chat ạ.
            </div>
          </div>
        </aside>
      </div>
    </Panel>
  );
}
