import React, { useState } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  StickySaveBar,
  UnsavedChangesDialog,
  UnsavedChangesProvider,
  useUnsavedChanges,
  useUnsavedChangesGuard,
} from "./unsavedChanges";

function DummyPanel({
  id,
  initialValue = "saved",
  valid = true,
  onSaveResult = true,
}: {
  id: string;
  initialValue?: string;
  valid?: boolean;
  onSaveResult?: boolean;
}) {
  const [saved, setSaved] = useState(initialValue);
  const [value, setValue] = useState(initialValue);
  const [saving, setSaving] = useState(false);

  const dirty = value !== saved;

  useUnsavedChangesGuard(id, {
    dirty,
    isValid: valid,
    saving,
    save: async () => {
      setSaving(true);
      await Promise.resolve();
      setSaving(false);
      if (!onSaveResult) return false;
      setSaved(value);
      return true;
    },
    reset: () => setValue(saved),
  });

  return (
    <input
      aria-label={`Field ${id}`}
      value={value}
      onChange={(e) => setValue(e.target.value)}
    />
  );
}

function DialogHarness({
  onSwitch,
}: {
  onSwitch: () => void;
}) {
  const { hasUnsavedChanges, canSave, isSaving, saveAll, resetAll } = useUnsavedChanges();
  const [open, setOpen] = useState(false);

  return (
    <>
      <button
        type="button"
        onClick={() => {
          if (hasUnsavedChanges) setOpen(true);
          else onSwitch();
        }}
      >
        Chuyển tab
      </button>
      <UnsavedChangesDialog
        isOpen={open}
        canSave={canSave}
        isSaving={isSaving}
        onStay={() => setOpen(false)}
        onDiscard={() => {
          resetAll();
          setOpen(false);
          onSwitch();
        }}
        onSaveAndSwitch={async () => {
          const ok = await saveAll();
          setOpen(false);
          if (ok) onSwitch();
        }}
      />
    </>
  );
}

describe("UnsavedChangesProvider, StickySaveBar, and UnsavedChangesDialog", () => {
  it("shows StickySaveBar and registers beforeunload only while dirty, and cleans up on reset or save", async () => {
    render(
      <UnsavedChangesProvider>
        <DummyPanel id="panel-a" />
        <StickySaveBar />
      </UnsavedChangesProvider>
    );

    // Clean: sticky bar hidden, beforeunload not prevented
    expect(screen.queryByText("Có thay đổi chưa lưu.")).not.toBeInTheDocument();
    const cleanEvent = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(cleanEvent);
    expect(cleanEvent.defaultPrevented).toBe(false);

    // Dirty: sticky bar visible, beforeunload prevented
    const input = screen.getByLabelText("Field panel-a");
    fireEvent.change(input, { target: { value: "edited" } });
    expect(screen.getByText("Có thay đổi chưa lưu.")).toBeInTheDocument();

    const dirtyEvent = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(dirtyEvent);
    expect(dirtyEvent.defaultPrevented).toBe(true);

    // Reset restores saved value and removes beforeunload listener
    fireEvent.click(screen.getByRole("button", { name: "Khôi phục" }));
    expect(input).toHaveValue("saved");
    expect(screen.queryByText("Có thay đổi chưa lưu.")).not.toBeInTheDocument();

    const afterResetEvent = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(afterResetEvent);
    expect(afterResetEvent.defaultPrevented).toBe(false);

    // Dirty again -> Save clears dirty state and hides bar
    fireEvent.change(input, { target: { value: "persisted" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu cấu hình" }));
    await waitFor(() => {
      expect(screen.queryByText("Có thay đổi chưa lưu.")).not.toBeInTheDocument();
    });
    expect(input).toHaveValue("persisted");
  });

  it("aggregates dirty and validation states across multiple mounted panels", async () => {
    render(
      <UnsavedChangesProvider>
        <DummyPanel id="business-api" valid={false} />
        <DummyPanel id="business-config" valid={true} />
        <StickySaveBar />
      </UnsavedChangesProvider>
    );

    // Edit only valid panel -> save enabled
    fireEvent.change(screen.getByLabelText("Field business-config"), { target: { value: "new-cfg" } });
    expect(screen.getByRole("button", { name: "Lưu cấu hình" })).toBeEnabled();

    // Also edit invalid panel -> save disabled
    fireEvent.change(screen.getByLabelText("Field business-api"), { target: { value: "bad-url" } });
    expect(screen.getByRole("button", { name: "Lưu cấu hình" })).toBeDisabled();

    // Reset reverts both panels
    fireEvent.click(screen.getByRole("button", { name: "Khôi phục" }));
    expect(screen.getByLabelText("Field business-config")).toHaveValue("saved");
    expect(screen.getByLabelText("Field business-api")).toHaveValue("saved");
    expect(screen.queryByText("Có thay đổi chưa lưu.")).not.toBeInTheDocument();
  });

  it("exposes accessible dialog semantics, supports Escape-to-cancel, and cancels navigation when save fails", async () => {
    const onSwitch = vi.fn();
    render(
      <UnsavedChangesProvider>
        <DummyPanel id="failing" onSaveResult={false} />
        <DialogHarness onSwitch={onSwitch} />
      </UnsavedChangesProvider>
    );

    fireEvent.change(screen.getByLabelText("Field failing"), { target: { value: "unsaved" } });
    fireEvent.click(screen.getByRole("button", { name: "Chuyển tab" }));

    const dialog = screen.getByRole("dialog", { name: "Bạn có thay đổi chưa lưu" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog).toHaveAttribute("aria-describedby");

    // Escape closes dialog and stays on panel
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(onSwitch).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Field failing")).toHaveValue("unsaved");

    // Save & switch fails -> closes dialog, cancels navigation, preserves unsaved value
    fireEvent.click(screen.getByRole("button", { name: "Chuyển tab" }));
    fireEvent.click(screen.getByRole("button", { name: "Lưu & chuyển" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(onSwitch).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Field failing")).toHaveValue("unsaved");
  });
});
