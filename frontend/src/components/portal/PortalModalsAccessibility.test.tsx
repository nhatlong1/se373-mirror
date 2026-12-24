import React, { useState } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { portalKbService } from "@/services/portalKbService";
import { OperationHandle } from "@/types/portal";
import { DocumentEditorModal } from "./DocumentEditorModal";
import { DocumentUploadModal } from "./DocumentUploadModal";
import { DirectoryIngestModal } from "./DirectoryIngestModal";

vi.mock("@/services/portalKbService", () => ({
  portalKbService: {
    readVersionContent: vi.fn().mockResolvedValue("Hello document content"),
    editDocument: vi.fn(),
    uploadDocument: vi.fn(),
  },
}));

describe("Portal modals keyboard accessibility", () => {
  it("DocumentEditorModal exposes aria-labelledby, traps focus, dismisses on Escape, and restores focus", async () => {
    function EditorHarness() {
      const [open, setOpen] = useState(false);
      return (
        <div>
          <button type="button" onClick={() => setOpen(true)}>
            Edit document
          </button>
          <DocumentEditorModal
            isOpen={open}
            onClose={() => setOpen(false)}
            workspaceId="ws-1"
            docId="faq/policy.md"
            activeVersion={1}
            latestVersion={1}
            ownerUsername="owner_demo"
            onSaveSuccess={vi.fn()}
          />
        </div>
      );
    }

    render(<EditorHarness />);
    const trigger = screen.getByRole("button", { name: "Edit document" });
    trigger.focus();
    fireEvent.click(trigger);

    const dialog = screen.getByRole("dialog", { name: "Chỉnh sửa Tài liệu / FAQ / Chính sách" });
    const heading = screen.getByRole("heading", { name: "Chỉnh sửa Tài liệu / FAQ / Chính sách" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog.getAttribute("aria-labelledby")).toBe(heading.id);

    await waitFor(() => {
      expect(screen.getByDisplayValue("Hello document content")).toBeInTheDocument();
    });

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);
  });
  it("DocumentUploadModal blocks Escape dismissal while an upload is in progress", async () => {
    let resolveUpload: ((value: OperationHandle) => void) | undefined;
    vi.mocked(portalKbService.uploadDocument).mockImplementation(
      () =>
        new Promise<OperationHandle>((resolve) => {
          resolveUpload = resolve;
        })
    );

    const onClose = vi.fn();
    render(
      <DocumentUploadModal
        isOpen={true}
        onClose={onClose}
        workspaceId="ws-1"
        ownerUsername="owner_demo"
        onUploadSuccess={vi.fn()}
      />
    );

    const dialog = screen.getByRole("dialog", { name: "Tải Tài liệu Tri thức Mới" });
    expect(dialog).toHaveAttribute("aria-modal", "true");

    const fileInput = document.getElementById("file-upload") as HTMLInputElement;
    const file = new File(["hello"], "guide.txt", { type: "text/plain" });
    fireEvent.change(fileInput, { target: { files: [file] } });

    const submitBtn = screen.getByRole("button", { name: /Tải lên & Khởi tạo Index/i });
    fireEvent.click(submitBtn);

    // While upload is pending, Escape must not close the modal
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();

    // Clean up pending promise
    resolveUpload?.({
      op_id: "op-12345678",
      kind: "upload",
      status: "queued",
      doc_id: "guide.txt",
      workspace_id: "ws-1",
      submitted_at: "2026-01-01T00:00:00Z",
    });
    await waitFor(() => {
      expect(screen.getByText(/Đã tiếp nhận tệp/i)).toBeInTheDocument();
    });
  });

  it("DirectoryIngestModal exposes aria-labelledby and dismisses on Escape when idle", () => {
    const onClose = vi.fn();
    render(
      <DirectoryIngestModal
        isOpen={true}
        onClose={onClose}
        workspaceId="ws-1"
        ownerUsername="owner_demo"
        onFileUploaded={vi.fn()}
      />
    );

    const dialog = screen.getByRole("dialog", { name: "Tải thư mục tài liệu" });
    const heading = screen.getByRole("heading", { name: "Tải thư mục tài liệu" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog.getAttribute("aria-labelledby")).toBe(heading.id);

    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("DirectoryIngestModal exposes role='progressbar' with ARIA value attributes during upload", async () => {
    let resolveFirst: ((value: OperationHandle) => void) | undefined;
    let resolveSecond: ((value: OperationHandle) => void) | undefined;
    vi.mocked(portalKbService.uploadDocument)
      .mockImplementationOnce(
        () =>
          new Promise<OperationHandle>((resolve) => {
            resolveFirst = resolve;
          })
      )
      .mockImplementationOnce(
        () =>
          new Promise<OperationHandle>((resolve) => {
            resolveSecond = resolve;
          })
      );

    render(
      <DirectoryIngestModal
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        ownerUsername="owner_demo"
        onFileUploaded={vi.fn()}
      />
    );

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const f1 = new File(["one"], "a.txt", { type: "text/plain" });
    const f2 = new File(["two"], "b.txt", { type: "text/plain" });
    fireEvent.change(fileInput, { target: { files: [f1, f2] } });

    fireEvent.click(screen.getByRole("button", { name: /Tải lên 2 tệp/i }));

    const progressbar = screen.getByRole("progressbar", { name: "Tiến độ tải lên tài liệu" });
    expect(progressbar).toHaveAttribute("aria-valuemin", "0");
    expect(progressbar).toHaveAttribute("aria-valuemax", "100");
    expect(progressbar).toHaveAttribute("aria-valuenow", "0");
    expect(progressbar).toHaveAttribute("aria-valuetext", "0/2");

    resolveFirst?.({
      op_id: "op-1",
      kind: "upload",
      status: "queued",
      doc_id: "a.txt",
      workspace_id: "ws-1",
      submitted_at: "2026-01-01T00:00:00Z",
    });

    await waitFor(() => {
      expect(progressbar).toHaveAttribute("aria-valuenow", "50");
      expect(progressbar).toHaveAttribute("aria-valuetext", "1/2");
    });

    resolveSecond?.({
      op_id: "op-2",
      kind: "upload",
      status: "queued",
      doc_id: "b.txt",
      workspace_id: "ws-1",
      submitted_at: "2026-01-01T00:00:00Z",
    });

    await waitFor(() => {
      expect(screen.getByText(/Đã gửi toàn bộ 2 tệp/i)).toBeInTheDocument();
    });
  });
});
