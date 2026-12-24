import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { IndexDocumentEntry } from "@/types/portal";
import { DocumentListView } from "./DocumentListView";

const DOCUMENTS: IndexDocumentEntry[] = [
  {
    doc_key: "key-1",
    doc_id: "chinh-sach-doi-tra.pdf",
    state: "ACTIVE",
    active_version: 2,
    latest_version: 2,
    updated_at: "2026-01-10T08:30:00Z",
  },
  {
    doc_key: "key-2",
    doc_id: "bang-gia-2026.xlsx",
    state: "ACTIVE",
    active_version: 1,
    latest_version: 1,
    updated_at: "2026-01-11T09:00:00Z",
  },
];

function renderList(overrides: Partial<React.ComponentProps<typeof DocumentListView>> = {}) {
  return render(
    <DocumentListView
      documents={DOCUMENTS}
      loading={false}
      error={null}
      onRefresh={vi.fn()}
      onOpenUpload={vi.fn()}
      onOpenDirectoryIngest={vi.fn()}
      onReconcile={vi.fn()}
      reconciling={false}
      onSelectDoc={vi.fn()}
      onUploadNewVersion={vi.fn()}
      onReindexDoc={vi.fn()}
      onRetractDoc={vi.fn()}
      onDeleteDoc={vi.fn()}
      onCancelOperation={vi.fn()}
      {...overrides}
    />
  );
}

describe("DocumentListView RowActionMenu", () => {
  it("labels each row trigger with its document name and supports full keyboard menu navigation", () => {
    const onSelectDoc = vi.fn();
    renderList({ onSelectDoc });

    const trigger1 = screen.getByRole("button", {
      name: "Thao tác cho chinh-sach-doi-tra.pdf",
    });
    const trigger2 = screen.getByRole("button", {
      name: "Thao tác cho bang-gia-2026.xlsx",
    });
    expect(trigger1).toBeInTheDocument();
    expect(trigger2).toBeInTheDocument();

    // Open with ArrowDown -> focuses first menuitem
    trigger1.focus();
    fireEvent.keyDown(trigger1, { key: "ArrowDown" });

    const menu = screen.getByRole("menu", {
      name: "Thao tác cho chinh-sach-doi-tra.pdf",
    });
    expect(trigger1).toHaveAttribute("aria-expanded", "true");
    expect(trigger1).toHaveAttribute("aria-controls", menu.getAttribute("id"));

    const items = screen.getAllByRole("menuitem");
    expect(items.length).toBeGreaterThan(2);
    expect(items[0]).toHaveFocus();
    expect(items[0]).toHaveAttribute("tabindex", "0");
    expect(items[1]).toHaveAttribute("tabindex", "-1");

    // ArrowDown moves focus and roving tabIndex
    fireEvent.keyDown(menu, { key: "ArrowDown" });
    expect(items[1]).toHaveFocus();
    expect(items[1]).toHaveAttribute("tabindex", "0");
    expect(items[0]).toHaveAttribute("tabindex", "-1");

    // End moves to last item
    fireEvent.keyDown(menu, { key: "End" });
    expect(items[items.length - 1]).toHaveFocus();

    // ArrowDown wraps to first item
    fireEvent.keyDown(menu, { key: "ArrowDown" });
    expect(items[0]).toHaveFocus();

    // ArrowUp wraps to last item
    fireEvent.keyDown(menu, { key: "ArrowUp" });
    expect(items[items.length - 1]).toHaveFocus();

    // Home moves back to first item
    fireEvent.keyDown(menu, { key: "Home" });
    expect(items[0]).toHaveFocus();

    // Escape closes menu and restores focus to trigger
    fireEvent.keyDown(menu, { key: "Escape" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(trigger1).toHaveAttribute("aria-expanded", "false");
    expect(trigger1).toHaveFocus();
  });

  it("opens on last item with ArrowUp and closes on Tab", () => {
    renderList();

    const trigger = screen.getByRole("button", {
      name: "Thao tác cho bang-gia-2026.xlsx",
    });
    trigger.focus();
    fireEvent.keyDown(trigger, { key: "ArrowUp" });

    const menu = screen.getByRole("menu", {
      name: "Thao tác cho bang-gia-2026.xlsx",
    });
    const items = screen.getAllByRole("menuitem");
    expect(items[items.length - 1]).toHaveFocus();

    fireEvent.keyDown(menu, { key: "Tab" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });
});
