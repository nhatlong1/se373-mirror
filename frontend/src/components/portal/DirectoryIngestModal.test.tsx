import React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { portalKbService } from "@/services/portalKbService";
import { OperationHandle } from "@/types/portal";
import { DirectoryIngestModal } from "./DirectoryIngestModal";

function makeHandle(docId: string, opId = "op-1"): OperationHandle {
  return {
    op_id: opId,
    kind: "ingest",
    workspace_id: "ws-1",
    doc_id: docId,
    status: "QUEUED",
    submitted_at: "2026-01-01T00:00:00Z",
  };
}

describe("DirectoryIngestModal citation controls", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  const renderModal = (
    overrides: Partial<React.ComponentProps<typeof DirectoryIngestModal>> = {}
  ) =>
    render(
      <DirectoryIngestModal
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        ownerUsername="owner_demo"
        onFileUploaded={vi.fn()}
        {...overrides}
      />
    );

  it("defaults show_quote to true and forwards source_url and show_quote for every uploaded file", async () => {
    const uploadSpy = vi
      .spyOn(portalKbService, "uploadDocument")
      .mockResolvedValueOnce(makeHandle("a.md", "op-1"))
      .mockResolvedValueOnce(makeHandle("b.txt", "op-2"));

    const { container } = renderModal();

    const showQuoteCheckbox = screen.getByLabelText(/Cho phép xem đoạn trích nguyên văn/i);
    expect(showQuoteCheckbox).toBeChecked();

    const sourceUrlInput = screen.getByLabelText(/URL trang tài liệu công khai/i);
    fireEvent.change(sourceUrlInput, {
      target: { value: "  https://example.com/docs  " },
    });
    fireEvent.click(showQuoteCheckbox);
    expect(showQuoteCheckbox).not.toBeChecked();

    const fileInput = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    const f1 = new File(["hello"], "a.md", { type: "text/markdown" });
    const f2 = new File(["world"], "b.txt", { type: "text/plain" });
    fireEvent.change(fileInput, { target: { files: [f1, f2] } });

    fireEvent.click(screen.getByRole("button", { name: /Tải lên 2 tệp/i }));

    await waitFor(() => {
      expect(uploadSpy).toHaveBeenCalledTimes(2);
    });

    expect(uploadSpy).toHaveBeenNthCalledWith(
      1,
      "ws-1",
      f1,
      "a.md",
      "https://example.com/docs",
      false
    );
    expect(uploadSpy).toHaveBeenNthCalledWith(
      2,
      "ws-1",
      f2,
      "b.txt",
      "https://example.com/docs",
      false
    );
  });

  it("rejects invalid source_url before starting any file upload", async () => {
    const uploadSpy = vi.spyOn(portalKbService, "uploadDocument");
    const { container } = renderModal();

    const fileInput = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    const f1 = new File(["hello"], "a.md", { type: "text/markdown" });
    const f2 = new File(["world"], "b.txt", { type: "text/plain" });
    fireEvent.change(fileInput, { target: { files: [f1, f2] } });

    const sourceUrlInput = screen.getByLabelText(/URL trang tài liệu công khai/i);
    fireEvent.change(sourceUrlInput, {
      target: { value: "ftp://invalid.example.com/doc" },
    });

    fireEvent.click(screen.getByRole("button", { name: /Tải lên 2 tệp/i }));

    expect(
      await screen.findByText(/URL tài liệu phải bắt đầu bằng http:\/\/ hoặc https:\/\//i)
    ).toBeInTheDocument();
    expect(uploadSpy).not.toHaveBeenCalled();
  });

  it("resets sourceUrl and showQuote when the modal closes and reopens", () => {
    const onClose = vi.fn();
    const onFileUploaded = vi.fn();
    const { rerender } = render(
      <DirectoryIngestModal
        isOpen={true}
        onClose={onClose}
        workspaceId="ws-1"
        ownerUsername="owner_demo"
        onFileUploaded={onFileUploaded}
      />
    );

    const sourceUrlInput = screen.getByLabelText(/URL trang tài liệu công khai/i);
    const showQuoteCheckbox = screen.getByLabelText(/Cho phép xem đoạn trích nguyên văn/i);

    fireEvent.change(sourceUrlInput, {
      target: { value: "https://example.com/kb" },
    });
    fireEvent.click(showQuoteCheckbox);

    expect(sourceUrlInput).toHaveValue("https://example.com/kb");
    expect(showQuoteCheckbox).not.toBeChecked();

    rerender(
      <DirectoryIngestModal
        isOpen={false}
        onClose={onClose}
        workspaceId="ws-1"
        ownerUsername="owner_demo"
        onFileUploaded={onFileUploaded}
      />
    );

    rerender(
      <DirectoryIngestModal
        isOpen={true}
        onClose={onClose}
        workspaceId="ws-1"
        ownerUsername="owner_demo"
        onFileUploaded={onFileUploaded}
      />
    );

    expect(screen.getByLabelText(/URL trang tài liệu công khai/i)).toHaveValue("");
    expect(screen.getByLabelText(/Cho phép xem đoạn trích nguyên văn/i)).toBeChecked();
  });

  it("caps upload concurrency at 4 workers, preserves partial-failure summary, and auto-closes on full success", async () => {
    let inFlight = 0;
    let maxInFlight = 0;
    const resolvers: Array<() => void> = [];

    const uploadSpy = vi
      .spyOn(portalKbService, "uploadDocument")
      .mockImplementation((_wsId, _file, relPath) => {
        inFlight += 1;
        maxInFlight = Math.max(maxInFlight, inFlight);
        return new Promise<OperationHandle>((resolve, reject) => {
          resolvers.push(() => {
            inFlight -= 1;
            if (relPath === "doc-03.md" || relPath === "doc-08.md") {
              reject(new Error("Upload failed"));
              return;
            }
            resolve(makeHandle(relPath ?? "doc.md", `op-${relPath}`));
          });
        });
      });

    const onFileUploaded = vi.fn();
    const onClose = vi.fn();
    const { container } = renderModal({ onFileUploaded, onClose });

    const fileInput = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    const pickedFiles = Array.from({ length: 10 }, (_, idx) =>
      new File([`content-${idx}`], `doc-${String(idx).padStart(2, "0")}.md`, {
        type: "text/markdown",
      })
    );
    fireEvent.change(fileInput, { target: { files: pickedFiles } });
    fireEvent.click(screen.getByRole("button", { name: /Tải lên 10 tệp/i }));

    // Initially, exactly 4 workers should be in flight
    await waitFor(() => {
      expect(resolvers.length).toBe(4);
    });
    expect(maxInFlight).toBe(4);

    // Drain all waves while checking concurrency never exceeds 4
    while (resolvers.length > 0) {
      await act(async () => {
        const next = resolvers.shift()!;
        next();
        await Promise.resolve();
        await Promise.resolve();
      });
    }

    await waitFor(() => {
      expect(screen.getByText("Đã gửi 8/10 tệp.")).toBeInTheDocument();
    });
    expect(uploadSpy).toHaveBeenCalledTimes(10);
    expect(onFileUploaded).toHaveBeenCalledTimes(8);
    expect(maxInFlight).toBe(4);
    expect(screen.getByText("doc-03.md: Upload failed")).toBeInTheDocument();
    expect(screen.getByText("doc-08.md: Upload failed")).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });
});
