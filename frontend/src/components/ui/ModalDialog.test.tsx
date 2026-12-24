import React, { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ModalDialog } from "./ModalDialog";

function ModalHarness({
  containment = "fixed",
  disableDismiss = false,
  onCloseSpy,
}: {
  containment?: "fixed" | "absolute";
  disableDismiss?: boolean;
  onCloseSpy?: () => void;
}) {
  const [open, setOpen] = useState(false);

  return (
    <div>
      <button type="button" onClick={() => setOpen(true)}>
        Launch modal
      </button>
      <ModalDialog
        isOpen={open}
        onClose={() => {
          onCloseSpy?.();
          setOpen(false);
        }}
        containment={containment}
        disableDismiss={disableDismiss}
      >
        {({ titleId }) => (
          <>
            <h2 id={titleId}>Dialog Heading</h2>
            <button type="button">First action</button>
            <button type="button" onClick={() => setOpen(false)}>
              Close action
            </button>
          </>
        )}
      </ModalDialog>
    </div>
  );
}

describe("ModalDialog", () => {
  it("exposes role=dialog, aria-modal=true, and aria-labelledby pointing to the heading", () => {
    render(<ModalHarness />);
    const trigger = screen.getByRole("button", { name: "Launch modal" });
    trigger.focus();
    fireEvent.click(trigger);

    const dialog = screen.getByRole("dialog", { name: "Dialog Heading" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    const heading = screen.getByRole("heading", { name: "Dialog Heading" });
    expect(dialog.getAttribute("aria-labelledby")).toBe(heading.id);
    expect(dialog.className).toContain("fixed");

    expect(document.activeElement).toBe(screen.getByRole("button", { name: "First action" }));

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);
  });

  it("supports absolute containment for widget overlays", () => {
    render(<ModalHarness containment="absolute" />);
    fireEvent.click(screen.getByRole("button", { name: "Launch modal" }));

    const dialog = screen.getByRole("dialog", { name: "Dialog Heading" });
    expect(dialog.className).toContain("absolute");
  });

  it("blocks Escape and backdrop dismissal when disableDismiss is true", () => {
    const onCloseSpy = vi.fn();
    render(<ModalHarness disableDismiss onCloseSpy={onCloseSpy} />);
    fireEvent.click(screen.getByRole("button", { name: "Launch modal" }));

    const dialog = screen.getByRole("dialog", { name: "Dialog Heading" });
    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.mouseDown(dialog);
    fireEvent.click(dialog);

    expect(onCloseSpy).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Dialog Heading" })).toBeInTheDocument();
  });
});
