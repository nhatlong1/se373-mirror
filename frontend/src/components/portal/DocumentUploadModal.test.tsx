import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { portalKbService } from "@/services/portalKbService";
import { OperationHandle } from "@/types/portal";
import { DocumentUploadModal } from "./DocumentUploadModal";

describe("DocumentUploadModal keyboard and accessibility", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  const renderModal = (
    overrides: Partial<React.ComponentProps<typeof DocumentUploadModal>> = {}
  ) =>
    render(
      <DocumentUploadModal
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="moc-mien-florist"
        ownerUsername="owner_mocmien"
        onUploadSuccess={vi.fn()}
        {...overrides}
      />
    );

  it("renders the upload trigger as an enabled native button in the tab order and hides the file input from AT", () => {
    const { container } = renderModal();

    const triggerButton = screen.getByRole("button", {
      name: /Bấm để chọn tệp/i,
    });
    expect(triggerButton.tagName).toBe("BUTTON");
    expect(triggerButton).toHaveAttribute("type", "button");
    expect(triggerButton).toBeEnabled();
    expect(triggerButton.tabIndex).toBe(0);
    expect(triggerButton.className).toContain("focus-visible:ring-2");

    triggerButton.focus();
    expect(triggerButton).toHaveFocus();

    // Ensure only phrasing content (no block <div> descendants) is nested inside the button.
    expect(triggerButton.querySelector("div")).toBeNull();

    const fileInput = container.querySelector<HTMLInputElement>(
      'input[type="file"]'
    );
    expect(fileInput).not.toBeNull();
    expect(fileInput).toHaveAttribute("tabindex", "-1");
    expect(fileInput).toHaveAttribute("aria-hidden", "true");
    expect(container.querySelector('label[for="file-upload"]')).toBeNull();
  });

  it("invokes the hidden file input when the upload trigger button is activated", () => {
    const { container } = renderModal();

    const fileInput = container.querySelector<HTMLInputElement>(
      'input[type="file"]'
    )!;
    const clickSpy = vi.spyOn(fileInput, "click").mockImplementation(() => {});

    const triggerButton = screen.getByRole("button", {
      name: /Bấm để chọn tệp/i,
    });
    fireEvent.click(triggerButton);
    expect(clickSpy).toHaveBeenCalledTimes(1);

    // Native <button type="button"> activates on Enter and Space in browsers,
    // which dispatch click events on the focused button.
    triggerButton.focus();
    fireEvent.keyDown(triggerButton, { key: "Enter", code: "Enter" });
    fireEvent.click(triggerButton);
    expect(clickSpy).toHaveBeenCalledTimes(2);

    fireEvent.keyDown(triggerButton, { key: " ", code: "Space" });
    fireEvent.click(triggerButton);
    expect(clickSpy).toHaveBeenCalledTimes(3);
  });

  it("updates button text, enables form submission on valid file selection, and resets input value", () => {
    const { container } = renderModal();

    const submitButton = screen.getByRole("button", {
      name: /Tải lên & Khởi tạo Index/i,
    });
    expect(submitButton).toBeDisabled();

    const fileInput = container.querySelector<HTMLInputElement>(
      'input[type="file"]'
    )!;
    const validFile = new File(["Chính sách đổi trả trong 7 ngày."], "policy.md", {
      type: "text/markdown",
    });

    fireEvent.change(fileInput, { target: { files: [validFile] } });

    expect(fileInput.value).toBe("");
    const updatedTrigger = screen.getByRole("button", { name: /policy\.md/i });
    expect(updatedTrigger).toBeInTheDocument();
    expect(updatedTrigger).toHaveTextContent(/KB/);
    expect(submitButton).toBeEnabled();
  });

  it("allows re-selecting the same file after a validation error", () => {
    const { container } = renderModal();

    const fileInput = container.querySelector<HTMLInputElement>(
      'input[type="file"]'
    )!;
    const emptyFile = new File([], "empty.md", { type: "text/markdown" });

    fireEvent.change(fileInput, { target: { files: [emptyFile] } });
    expect(screen.getByText(/Tệp rỗng \(0 bytes\)/i)).toBeInTheDocument();
    expect(fileInput.value).toBe("");

    const validFile = new File(["Nội dung hợp lệ"], "empty.md", {
      type: "text/markdown",
    });
    fireEvent.change(fileInput, { target: { files: [validFile] } });
    expect(screen.queryByText(/Tệp rỗng \(0 bytes\)/i)).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /empty\.md/i })
    ).toBeInTheDocument();
  });

  it("disables the upload trigger and ignores drag-and-drop while uploading", async () => {
    let resolveUpload!: (handle: OperationHandle) => void;
    const uploadPromise = new Promise<OperationHandle>((resolve) => {
      resolveUpload = resolve;
    });

    vi.spyOn(portalKbService, "uploadDocument").mockReturnValue(uploadPromise);

    const { container } = renderModal();
    const fileInput = container.querySelector<HTMLInputElement>(
      'input[type="file"]'
    )!;
    const clickSpy = vi.spyOn(fileInput, "click").mockImplementation(() => {});

    const validFile = new File(["Nội dung tài liệu"], "guide.txt", {
      type: "text/plain",
    });
    fireEvent.change(fileInput, { target: { files: [validFile] } });

    const submitButton = screen.getByRole("button", {
      name: /Tải lên & Khởi tạo Index/i,
    });
    fireEvent.click(submitButton);

    const triggerButton = screen.getByRole("button", { name: /guide\.txt/i });
    await waitFor(() => {
      expect(triggerButton).toBeDisabled();
    });

    fireEvent.click(triggerButton);
    expect(clickSpy).not.toHaveBeenCalled();

    // Drag-and-drop should be ignored while loading is true.
    const dropzone = triggerButton.parentElement!;
    const droppedFile = new File(["Tệp khác"], "other.txt", {
      type: "text/plain",
    });
    fireEvent.drop(dropzone, {
      dataTransfer: { files: [droppedFile] },
    });
    expect(
      screen.getByRole("button", { name: /guide\.txt/i })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /other\.txt/i })
    ).not.toBeInTheDocument();

    resolveUpload({
      op_id: "op-1234567890",
      parent_id: null,
      kind: "ingest",
      workspace_id: "moc-mien-florist",
      doc_id: "guide.txt",
      status: "QUEUED",
      submitted_at: "2026-12-23T00:00:00Z",
    });

    await waitFor(() => {
      expect(triggerButton).toBeEnabled();
    });
  });

  it("resets selected file state when closed and reopened", () => {
    const onClose = vi.fn();
    const onUploadSuccess = vi.fn();
    const { container, rerender } = render(
      <DocumentUploadModal
        isOpen={true}
        onClose={onClose}
        workspaceId="moc-mien-florist"
        ownerUsername="owner_mocmien"
        onUploadSuccess={onUploadSuccess}
      />
    );

    const fileInput = container.querySelector<HTMLInputElement>(
      'input[type="file"]'
    )!;
    const validFile = new File(["Nội dung"], "faq.md", {
      type: "text/markdown",
    });
    fireEvent.change(fileInput, { target: { files: [validFile] } });
    expect(screen.getByRole("button", { name: /faq\.md/i })).toBeInTheDocument();

    rerender(
      <DocumentUploadModal
        isOpen={false}
        onClose={onClose}
        workspaceId="moc-mien-florist"
        ownerUsername="owner_mocmien"
        onUploadSuccess={onUploadSuccess}
      />
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    rerender(
      <DocumentUploadModal
        isOpen={true}
        onClose={onClose}
        workspaceId="moc-mien-florist"
        ownerUsername="owner_mocmien"
        onUploadSuccess={onUploadSuccess}
      />
    );
    expect(
      screen.getByRole("button", { name: /Bấm để chọn tệp/i })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /faq\.md/i })
    ).not.toBeInTheDocument();
  });
});
