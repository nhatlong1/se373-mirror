"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import { AlertTriangle, RotateCcw, Save } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { ModalDialog } from "@/components/ui/ModalDialog";

export interface UnsavedChangesEntry {
  dirty: boolean;
  isValid: boolean;
  saving: boolean;
  save: () => Promise<boolean>;
  reset: () => void;
}

interface EntryFlags {
  dirty: boolean;
  isValid: boolean;
  saving: boolean;
}

interface EntryHandlers {
  save: () => Promise<boolean>;
  reset: () => void;
}

export interface UnsavedChangesContextValue {
  hasUnsavedChanges: boolean;
  canSave: boolean;
  isSaving: boolean;
  saveAll: () => Promise<boolean>;
  resetAll: () => void;
  registerEntry: (id: string, entry: UnsavedChangesEntry) => void;
  unregisterEntry: (id: string) => void;
}

const NOOP_CONTEXT: UnsavedChangesContextValue = {
  hasUnsavedChanges: false,
  canSave: false,
  isSaving: false,
  saveAll: async () => true,
  resetAll: () => {},
  registerEntry: () => {},
  unregisterEntry: () => {},
};

const UnsavedChangesContext = createContext<UnsavedChangesContextValue>(NOOP_CONTEXT);

export function UnsavedChangesProvider({ children }: { children: React.ReactNode }) {
  const [flagsById, setFlagsById] = useState<Record<string, EntryFlags>>({});
  const flagsRef = useRef<Record<string, EntryFlags>>({});
  const handlersRef = useRef<Map<string, EntryHandlers>>(new Map());
  const savingAllRef = useRef(false);

  const registerEntry = useCallback((id: string, entry: UnsavedChangesEntry) => {
    handlersRef.current.set(id, { save: entry.save, reset: entry.reset });
    const prev = flagsRef.current[id];
    if (
      prev &&
      prev.dirty === entry.dirty &&
      prev.isValid === entry.isValid &&
      prev.saving === entry.saving
    ) {
      return;
    }
    const nextFlags: EntryFlags = {
      dirty: entry.dirty,
      isValid: entry.isValid,
      saving: entry.saving,
    };
    flagsRef.current = { ...flagsRef.current, [id]: nextFlags };
    setFlagsById(flagsRef.current);
  }, []);

  const unregisterEntry = useCallback((id: string) => {
    handlersRef.current.delete(id);
    if (!(id in flagsRef.current)) return;
    const next = { ...flagsRef.current };
    delete next[id];
    flagsRef.current = next;
    setFlagsById(next);
  }, []);

  const entries = Object.values(flagsById);
  const dirtyEntries = entries.filter((e) => e.dirty);
  const hasUnsavedChanges = dirtyEntries.length > 0;
  const isSaving = entries.some((e) => e.saving);
  const canSave = hasUnsavedChanges && !isSaving && dirtyEntries.every((e) => e.isValid);

  useEffect(() => {
    if (!hasUnsavedChanges) return;
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => {
      window.removeEventListener("beforeunload", handleBeforeUnload);
    };
  }, [hasUnsavedChanges]);

  const saveAll = useCallback(async (): Promise<boolean> => {
    if (savingAllRef.current) return false;
    const dirtyIds = Object.entries(flagsRef.current)
      .filter(([, flags]) => flags.dirty)
      .map(([id]) => id);
    if (dirtyIds.length === 0) return true;
    const allValid = dirtyIds.every((id) => flagsRef.current[id]?.isValid);
    if (!allValid) return false;

    savingAllRef.current = true;
    try {
      let allSucceeded = true;
      for (const id of dirtyIds) {
        const handler = handlersRef.current.get(id);
        if (!handler) continue;
        const ok = await handler.save();
        if (!ok) {
          allSucceeded = false;
        }
      }
      return allSucceeded;
    } finally {
      savingAllRef.current = false;
    }
  }, []);

  const resetAll = useCallback(() => {
    for (const [id, flags] of Object.entries(flagsRef.current)) {
      if (!flags.dirty) continue;
      handlersRef.current.get(id)?.reset();
    }
  }, []);

  const value = useMemo<UnsavedChangesContextValue>(
    () => ({
      hasUnsavedChanges,
      canSave,
      isSaving,
      saveAll,
      resetAll,
      registerEntry,
      unregisterEntry,
    }),
    [hasUnsavedChanges, canSave, isSaving, saveAll, resetAll, registerEntry, unregisterEntry]
  );

  return (
    <UnsavedChangesContext.Provider value={value}>
      {children}
    </UnsavedChangesContext.Provider>
  );
}

export function useUnsavedChanges() {
  return useContext(UnsavedChangesContext);
}

/**
 * Registers a mounted configuration panel with the portal's shared unsaved-changes guard.
 * Safe to call outside `UnsavedChangesProvider` (becomes a no-op in isolated unit tests).
 */
export function useUnsavedChangesGuard(id: string, entry: UnsavedChangesEntry) {
  const { registerEntry, unregisterEntry } = useUnsavedChanges();
  const saveRef = useRef(entry.save);
  const resetRef = useRef(entry.reset);

  useEffect(() => {
    saveRef.current = entry.save;
    resetRef.current = entry.reset;
  }, [entry.save, entry.reset]);

  const stableSave = useCallback(() => saveRef.current(), []);
  const stableReset = useCallback(() => resetRef.current(), []);

  useEffect(() => {
    registerEntry(id, {
      dirty: entry.dirty,
      isValid: entry.isValid,
      saving: entry.saving,
      save: stableSave,
      reset: stableReset,
    });
  }, [id, entry.dirty, entry.isValid, entry.saving, registerEntry, stableSave, stableReset]);

  useEffect(() => {
    return () => {
      unregisterEntry(id);
    };
  }, [id, unregisterEntry]);
}

export function StickySaveBar() {
  const { hasUnsavedChanges, canSave, isSaving, saveAll, resetAll } = useUnsavedChanges();

  if (!hasUnsavedChanges) return null;

  return (
    <div
      role="region"
      aria-label="Thao tác lưu cấu hình"
      className="sticky bottom-0 z-30 border-t border-edgeHair bg-surface shadow-card"
    >
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
        <div role="status" className="flex items-center gap-2 text-xs text-ink">
          <AlertTriangle
            className="h-4 w-4 shrink-0 text-status-high"
            strokeWidth={2}
            aria-hidden="true"
          />
          <span className="font-medium">Có thay đổi chưa lưu.</span>
          {!canSave && !isSaving && (
            <span className="text-ink-mute">
              Vui lòng sửa các trường chưa hợp lệ trước khi lưu.
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={resetAll}
            disabled={isSaving}
          >
            <RotateCcw className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
            Khôi phục
          </Button>
          <Button
            variant="primary"
            size="sm"
            onClick={() => void saveAll()}
            disabled={!canSave || isSaving}
          >
            <Save className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
            {isSaving ? "Đang lưu..." : "Lưu cấu hình"}
          </Button>
        </div>
      </div>
    </div>
  );
}

export interface UnsavedChangesDialogProps {
  isOpen: boolean;
  canSave: boolean;
  isSaving: boolean;
  onStay: () => void;
  onDiscard: () => void;
  onSaveAndSwitch: () => void;
}

export function UnsavedChangesDialog({
  isOpen,
  canSave,
  isSaving,
  onStay,
  onDiscard,
  onSaveAndSwitch,
}: UnsavedChangesDialogProps) {
  const descId = useId();

  return (
    <ModalDialog
      isOpen={isOpen}
      onClose={onStay}
      disableDismiss={isSaving}
      title="Bạn có thay đổi chưa lưu"
      ariaDescribedBy={descId}
      panelClassName="relative max-h-[calc(100vh-2rem)] w-full max-w-md overflow-y-auto rounded-xl border border-edgeHair bg-surface p-6 text-ink shadow-card"
    >
      <div id={descId} className="mt-2 space-y-2 text-xs leading-relaxed text-ink-soft">
        <p>
          Các thay đổi bạn vừa nhập chưa được lưu. Nếu rời khỏi mục này ngay bây giờ, dữ liệu chưa
          lưu sẽ bị mất.
        </p>
        {!canSave && !isSaving && (
          <p className="rounded-lg border border-status-high/30 bg-status-high/10 px-3 py-2 text-status-high">
            Biểu mẫu hiện có trường chưa hợp lệ nên chưa thể lưu. Hãy ở lại để chỉnh sửa hoặc bỏ
            thay đổi để tiếp tục chuyển.
          </p>
        )}
      </div>

      <div className="mt-5 flex flex-wrap items-center justify-end gap-2">
        <Button variant="outline" size="sm" onClick={onStay} disabled={isSaving}>
          Ở lại
        </Button>
        <Button variant="danger" size="sm" onClick={onDiscard} disabled={isSaving}>
          Bỏ thay đổi &amp; chuyển
        </Button>
        <Button
          variant="primary"
          size="sm"
          onClick={onSaveAndSwitch}
          disabled={!canSave || isSaving}
        >
          {isSaving ? "Đang lưu..." : "Lưu & chuyển"}
        </Button>
      </div>
    </ModalDialog>
  );
}
