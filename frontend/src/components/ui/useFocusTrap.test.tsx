import React, { useRef, useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useFocusTrap } from "./useFocusTrap";

function TrapHarness({
  onEscape,
  unmountTriggerOnOpen = false,
  empty = false,
}: {
  onEscape?: () => void;
  unmountTriggerOnOpen?: boolean;
  empty?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);

  useFocusTrap(containerRef, {
    isActive: open,
    onEscape: () => {
      onEscape?.();
      setOpen(false);
    },
  });

  return (
    <div>
      <main data-testid="main-landmark">
        {!(unmountTriggerOnOpen && open) && (
          <button type="button" onClick={() => setOpen(true)}>
            Open overlay
          </button>
        )}
        <button type="button">Background action</button>
      </main>
      {open && (
        <div ref={containerRef} role="dialog" aria-modal="true" data-testid="trap-dialog">
          {!empty && (
            <>
              <button type="button">First</button>
              <button type="button" disabled>
                Disabled
              </button>
              <button type="button" onClick={() => setOpen(false)}>
                Last
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}

function NestedTrapHarness() {
  const [outerOpen, setOuterOpen] = useState(false);
  const [innerOpen, setInnerOpen] = useState(false);
  const outerRef = useRef<HTMLDivElement | null>(null);
  const innerRef = useRef<HTMLDivElement | null>(null);

  useFocusTrap(outerRef, {
    isActive: outerOpen,
    onEscape: () => setOuterOpen(false),
  });
  useFocusTrap(innerRef, {
    isActive: innerOpen,
    onEscape: () => setInnerOpen(false),
  });

  return (
    <div>
      <button type="button" onClick={() => setOuterOpen(true)}>
        Open outer
      </button>
      {outerOpen && (
        <div ref={outerRef} role="dialog" aria-label="Outer">
          <button type="button" onClick={() => setInnerOpen(true)}>
            Open inner
          </button>
          <button type="button" onClick={() => setOuterOpen(false)}>
            Close outer
          </button>
        </div>
      )}
      {innerOpen && (
        <div ref={innerRef} role="dialog" aria-label="Inner">
          <button type="button">Inner first</button>
          <button type="button" onClick={() => setInnerOpen(false)}>
            Close inner
          </button>
        </div>
      )}
    </div>
  );
}

describe("useFocusTrap", () => {
  it("moves focus to first tabbable element, wraps Tab/Shift+Tab, marks background inert, and restores focus on close", () => {
    render(<TrapHarness />);
    const trigger = screen.getByRole("button", { name: "Open overlay" });
    const main = screen.getByTestId("main-landmark");

    trigger.focus();
    fireEvent.click(trigger);

    const first = screen.getByRole("button", { name: "First" });
    const last = screen.getByRole("button", { name: "Last" });

    expect(document.activeElement).toBe(first);
    expect(main).toHaveAttribute("inert");

    // Shift+Tab on first wraps to last
    fireEvent.keyDown(first, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(last);

    // Tab on last wraps to first
    fireEvent.keyDown(last, { key: "Tab" });
    expect(document.activeElement).toBe(first);

    // Close via Escape restores focus and removes inert
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("trap-dialog")).not.toBeInTheDocument();
    expect(main).not.toHaveAttribute("inert");
    expect(document.activeElement).toBe(trigger);
  });

  it("focuses the container itself when there are no tabbable descendants", () => {
    render(<TrapHarness empty />);
    const trigger = screen.getByRole("button", { name: "Open overlay" });
    trigger.focus();
    fireEvent.click(trigger);

    const dialog = screen.getByTestId("trap-dialog");
    expect(document.activeElement).toBe(dialog);

    fireEvent.keyDown(dialog, { key: "Tab" });
    expect(document.activeElement).toBe(dialog);
  });

  it("falls back to a safe landmark when the trigger unmounts while the overlay is open", () => {
    const onEscape = vi.fn();
    render(<TrapHarness unmountTriggerOnOpen onEscape={onEscape} />);
    const trigger = screen.getByRole("button", { name: "Open overlay" });
    const main = screen.getByTestId("main-landmark");

    trigger.focus();
    fireEvent.click(trigger);
    expect(screen.queryByRole("button", { name: "Open overlay" })).not.toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(onEscape).toHaveBeenCalledTimes(1);
    expect(document.activeElement).toBe(main);
    expect(document.activeElement).not.toBe(document.body);
  });

  it("handles nested overlays via stack so Escape only closes the topmost overlay", () => {
    render(<NestedTrapHarness />);

    const openOuter = screen.getByRole("button", { name: "Open outer" });
    openOuter.focus();
    fireEvent.click(openOuter);

    const openInner = screen.getByRole("button", { name: "Open inner" });
    expect(document.activeElement).toBe(openInner);

    fireEvent.click(openInner);
    const innerFirst = screen.getByRole("button", { name: "Inner first" });
    expect(document.activeElement).toBe(innerFirst);

    // First Escape closes only inner overlay and restores focus to openInner
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Inner" })).not.toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Outer" })).toBeInTheDocument();
    expect(document.activeElement).toBe(openInner);

    // Second Escape closes outer overlay and restores focus to openOuter
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Outer" })).not.toBeInTheDocument();
    expect(document.activeElement).toBe(openOuter);
  });
});
